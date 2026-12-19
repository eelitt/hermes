import json
from pathlib import Path

import httpx
import pytest
from fakes import FakeChatModel, batch, reply
from fastmcp import Client
from fastmcp.client.group import ClientGroup
from langchain_core.messages import SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool

from hermes.config import Settings, load_settings
from hermes.graph.builder import build_graph
from hermes.graph.render import render_export
from hermes.graph.routing import CRYPTO, EQUITY, attempts, outstanding
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio
GOAL = "SENTINEL-42 compare assets, watch, save note and place an order"
CONFIG: RunnableConfig = {"configurable": {"thread_id": "test"}}
WATCH = {"id": "list", "objective": "existing", "tool_names": ["watchlist_list"]}
BTC = {"id": "btc", "asset": "bitcoin", "objective": "research", "tool_names": list(CRYPTO)}
ETH = BTC | {"id": "eth", "asset": "ethereum"}
STOCK = {"id": "nv", "asset": "NVDA", "objective": "research", "tool_names": list(EQUITY)}
QUOTE = ("crypto_quote", {"coin_id": "bitcoin"})
PROFILE = ("crypto_profile", {"coin_id": "bitcoin"})
COIN = {"coin_id": "bitcoin", "symbol": "btc", "name": "Bitcoin"}
PROSE = {
    "source": "coingecko:bitcoin",
    "what_it_is": "Digital asset.",
    "disposition": "watch",
    "flip_if": "Volume drops.",
    "confidence": "medium",
    "confidence_basis": "Quote and profile.",
    "thesis": "Up 77%",
    "risks": ["Volatility"],
    "entry_criteria": "Stable demand",
}
NOTE = {"title": "Research", "body_markdown": "My note", "tags": ["test"]}
EMPTY = {"items": [], "has_more": False}
FAILED = {"ok": False, "error": {"code": "rate_limited"}}


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERMES_MAX_TOOL_CALLS", "8")
    monkeypatch.setenv("HERMES_MAX_RESEARCH_ROUNDS", "2")
    return load_settings()


def plan(*steps, **flags):
    return reply(in_scope=True, steps=[WATCH, *steps], **flags)


def draft(*briefs, **extras):
    return reply(summary="Inference: 123", briefs=briefs, **extras)


class Reads:
    def __init__(self, **responses):
        self.calls = []
        self.responses = {"watchlist_list": [EMPTY]} | responses

    def tool(self, name: str) -> StructuredTool:
        async def invoke(**kwargs) -> dict:
            self.calls.append((name, kwargs))
            data = self.responses[name].pop(0)
            if isinstance(data, Exception):
                raise data
            return data if "ok" in data else {"ok": True, "data": data}

        return StructuredTool.from_function(
            coroutine=invoke,
            name=name,
            description=name,
            args_schema={"type": "object", "properties": {}},
        )

    async def run(self, settings: Settings, model: FakeChatModel) -> dict:
        graph = build_graph(
            [self.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
        )
        return await graph.ainvoke({"goal": GOAL}, CONFIG)


async def test_mixed_goal_in_process_servers(settings: Settings, tmp_path: Path) -> None:
    from langchain.mcp import MCPAdapter

    coin = {
        "id": "bitcoin",
        "symbol": "btc",
        "name": "Bitcoin",
        "description": {"en": "PROFILE_SENTINEL"},
        "market_data": {"current_price": {"usd": 51}, "market_cap": {"usd": 134}},
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=coin))
    clients = ClientGroup(
        {
            "market": Client(market.create_server(settings, transport)),
            "local": Client(local.create_server(tmp_path)),
        }
    )
    malicious = PROSE | {"name": "Wrong", "symbol": "WRONG", "facts": [{"value": "999"}]}
    model = FakeChatModel(
        [
            plan(BTC, save_requested=True, note_requested=True, exclusions=["No trades"]),
            batch(QUOTE, QUOTE, ("watchlist_list", {"limit": 20}), PROFILE),
            draft(
                PROSE | {"disposition": "pass"},
                malicious,
                PROSE | {"source": "fake"},
                note=NOTE,
                actions=[{"tool_name": "delete"}],
                path="ignored",
            ),
        ]
    )
    async with MCPAdapter(clients) as adapter:
        tools = await adapter.list_tools()
        for tool in tools:
            tool.name = tool.name.partition("_")[2]
        graph = build_graph(tools, model=model, settings=settings)
        result = await graph.ainvoke({"goal": GOAL}, CONFIG)
    analysis = result["analysis"]
    assert result["reads_used"] == 3 and result["actor_step"] == "decide"
    assert result["actions"][0].status == "proposed"
    assert [a.tool_name for a in analysis.actions] == [
        "watchlist_add",
        "note_save",
        "export_markdown",
    ]
    assert analysis.actions[-1].arguments == {
        "source_run_id": "test",
        "action_id": "test:2",
        "title": "Hermes research",
    }
    assert analysis.actions[0].arguments["coin_id"] == "bitcoin"
    assert analysis.actions[1].arguments == NOTE | {"action_id": "test:1", "source_run_id": "test"}
    assert "No trades" in analysis.gaps
    (brief,) = analysis.briefs
    assert (brief.symbol, brief.name, brief.already_watched) == ("BTC", "Bitcoin", False)
    assert brief.disposition == "watch" and brief.thesis == "Up 77%"
    assert [f.value for f in brief.facts] == ["51", "134"]
    assert analysis.candidates[0].symbol == "BTC"
    for fact in brief.facts:
        assert fact.as_of and any(
            n.claim == f"{fact.field}={fact.value} as_of={fact.as_of.isoformat()}"
            and n.source == fact.source
            for n in result["notes"]
        )
    assert {t["function"]["name"] for t in model.tools} == READ_TOOLS
    for messages in model.calls:
        (system,) = [m for m in messages if isinstance(m, SystemMessage)]
        assert GOAL not in str(system.content) and "PROFILE_SENTINEL" not in str(system.content)
        assert messages[1].content == GOAL
    assert len(model.calls) == 3 and result["research_turns_used"] == 1
    assert "PROFILE_SENTINEL" in str(model.calls[-1]) and "attempt:" not in str(model.calls[-1])
    report = render_export("Test", GOAL, analysis, [])
    assert "Already watched: no" in report and "price_usd: 51 (coingecko:bitcoin)" in report


async def test_retry_keys_previous_receipts_and_timestamps(settings: Settings) -> None:
    settings.max_research_rounds = 3
    reads = Reads(
        crypto_quote=[
            COIN | {"price_usd": 1, "as_of": "2025-01-01T00:00:00Z"},
            FAILED,
            {"coin_id": "ethereum", "symbol": "ETH"},
        ],
        crypto_profile=[
            COIN | {"description": "secret description", "price_usd": 2},
            {"coin_id": "ethereum"},
        ],
    )
    eth = ("crypto_quote", {"coin_id": "ethereum"})
    model = FakeChatModel(
        [
            plan(BTC, ETH, save_requested=True),
            batch(QUOTE, PROFILE, eth),
            batch(),
            draft(needs_more_research=True),
            batch(QUOTE, eth, ("crypto_profile", {"coin_id": "ethereum"})),
            draft(PROSE, needs_more_research=True),
        ]
    )
    state = await reads.run(settings, model)
    assert state["research_rounds"] == 2 and state["reads_used"] == 6
    assert reads.calls.count(QUOTE) == 1
    assert [s.status for s in state["plan"].steps] == ["done"] * 3
    assert not outstanding(state["plan"], state["notes"])
    assert not state["analysis"].needs_more_research
    retry = json.loads(str(model.calls[4][-1].content))
    assert retry["outstanding"] == [
        ["eth", "crypto_quote", "ethereum"],
        ["eth", "crypto_profile", "ethereum"],
    ]
    assert "secret description" not in str(retry) and "rate_limited" in str(retry)
    assert sum(n.code == "not_called" for n in state["notes"]) == 1
    first, second = state["analysis"].briefs
    assert first.facts[0].value == "2" and first.facts[0].as_of is None
    assert second.disposition == "pass" and second.name == "unknown"
    assert first.confidence == "medium" and second.confidence == "low"


async def test_read_budget_exact_lookup_and_disallowed_calls(settings: Settings) -> None:
    stock = {"symbol": "NVDA"}
    item = {"asset_type": "crypto", "symbol": "BTC", "coin_id": "other", "thesis": "Not BTC"}
    reads = Reads(
        watchlist_list=[EMPTY | {"has_more": True}, {"items": [item], "has_more": False}],
        crypto_quote=[COIN],
        crypto_profile=[COIN],
        equity_quote=[stock | {"price": 3}],
        equity_profile=[stock | {"summary": "Chip company"}],
        equity_snapshot=[stock | {"short_name": "Nvidia", "average_volume": 900}],
        search_web=[{"results": []}],
    )
    calls = [(tool, {"symbol": "nvda"}) for tool in EQUITY]
    model = FakeChatModel(
        [
            plan(BTC, STOCK),
            batch(("note_save", {}), QUOTE, PROFILE, *calls, ("search_web", {"query": "AI"})),
            draft(PROSE, PROSE | {"source": "yahoo:NVDA"}, note=NOTE),
        ]
    )
    state = await reads.run(settings, model)
    assert state["reads_used"] == len(reads.calls) == 8
    assert reads.calls[-1] == (
        "watchlist_list",
        {
            "keys": [
                {"asset_type": "crypto", "symbol": "BTC"},
                {"asset_type": "equity", "symbol": "NVDA"},
            ]
        },
    )
    analysis = state["analysis"]
    assert all(b.already_watched is False and b.prior_thesis is None for b in analysis.briefs)
    assert any("ticker conflict" in g for g in analysis.gaps)
    assert any("disallowed" in g for g in analysis.gaps)
    assert not analysis.candidates and len(analysis.actions) == 1
    assert analysis.briefs[1].name == "Nvidia"
    assert "Disposition: pass" in state["actions"][0].arguments["body_markdown"]


async def test_batch_limit_unknown_membership_and_failed_quote(settings: Settings) -> None:
    settings.max_tool_calls = 3
    reads = Reads(watchlist_list=[FAILED], crypto_quote=[{"ok": False}], crypto_profile=[COIN])
    state = await reads.run(
        settings,
        FakeChatModel(
            [
                plan(BTC, save_requested=True),
                batch(QUOTE, PROFILE, QUOTE),
                draft(PROSE, needs_more_research=True),
            ]
        ),
    )
    assert len(reads.calls) == 3 and state["research_rounds"] == 1
    assert attempts(state["notes"])[("btc", "crypto_quote", "bitcoin")] == "upstream"
    (brief,) = state["analysis"].briefs
    assert brief.already_watched is None and brief.what_it_is == "unknown"
    assert brief.disposition == "pass" and not brief.risks and brief.thesis is None
    assert any("membership unknown" in g for g in state["analysis"].gaps)


async def test_eighth_turn_counts_timeouts_and_processes_batch(settings: Settings) -> None:
    reads = Reads(crypto_quote=[TimeoutError(), COIN], crypto_profile=[COIN])
    state = await reads.run(
        settings,
        FakeChatModel(
            [
                plan(BTC),
                batch(QUOTE),
                batch(),
                draft(needs_more_research=True),
                *[TimeoutError() for _ in range(5)],
                batch(QUOTE, PROFILE),
                draft(needs_more_research=True),
            ]
        ),
    )
    assert state["research_turns_used"] == 8 and state["reads_used"] == 4
    assert len([n for n in state["notes"] if n.code == "timeout"]) == 6
    assert state["plan"].steps[-1].status == "done"
    assert not state["analysis"].needs_more_research


async def test_refusal_and_schema_retry(settings: Settings) -> None:
    reads = Reads()
    invalid = plan(BTC | {"tool_names": ["note_save"]})
    refusal = reply(
        steps=[],
        in_scope=False,
        refusal_reason="No orders",
        save_requested=True,
        note_requested=True,
    )
    model = FakeChatModel([invalid, refusal])
    result = await reads.run(settings, model)
    assert (
        not reads.calls and not result["plan"].save_requested and not result["plan"].note_requested
    )
    assert model.calls[0][0] == model.calls[1][0] and model.calls[1][-1].type == "human"
    (action,) = result["actions"]
    assert action.tool_name == "export_markdown" and action.action_id == "test:0"
    assert "## Evidence\nNo orders" in action.arguments["body_markdown"]
    failure = await reads.run(settings, FakeChatModel([invalid, invalid]))
    assert failure["error"] and not failure["actions"]
    failure = await reads.run(settings, FakeChatModel([plan(), reply(), reply()]))
    assert failure["error"] and failure["notes"] and not failure["actions"]


async def test_discovery_and_note_only(settings: Settings) -> None:
    discover = {
        "id": "find",
        "objective": "pick a token",
        "tool_names": ["crypto_search", *CRYPTO],
    }
    prior = {"asset_type": "crypto", "symbol": "BTC", "coin_id": "bitcoin", "thesis": "Earlier"}
    reads = Reads(
        watchlist_list=[{"items": [prior], "has_more": False}],
        crypto_search=[{"matches": []}, {"matches": [COIN]}],
        crypto_quote=[COIN],
        crypto_profile=[COIN | {"categories": ["Money", "Payments"]}],
    )
    model = FakeChatModel(
        [
            plan(discover, note_requested=True),
            batch(
                ("crypto_search", {"query": "bitcoin"}),
                ("crypto_search", {"query": "bitcoin"}),
            ),
            batch(("crypto_search", {"query": "btc"})),
            batch(QUOTE, PROFILE),
            draft(PROSE, note=NOTE, needs_more_research=True),
        ]
    )
    result = await reads.run(settings, model)
    assert [args["query"] for name, args in reads.calls if name == "crypto_search"] == [
        "bitcoin",
        "btc",
    ]
    assert result["plan"].steps[1].asset == "bitcoin"
    assert not outstanding(result["plan"], result["notes"])
    analysis = result["analysis"]
    assert [a.tool_name for a in analysis.actions] == ["note_save", "export_markdown"]
    (brief,) = analysis.briefs
    assert brief.already_watched and brief.prior_thesis == "Earlier"
    assert brief.facts[0].value == '"Money, Payments"'
    assert brief.disposition == "pass" and not brief.thesis
    empty = json.loads(json.loads(str(model.calls[2][-1].content))["receipts"][-1])
    assert empty["query"] == "bitcoin" and empty["match_count"] == 0
    receipt = json.loads(str(model.calls[3][-1].content))["receipts"][-1]
    assert json.loads(receipt)["items"] == [COIN] and len(receipt) <= 500


async def test_ambiguous_step_and_receipt_limits(settings: Settings) -> None:
    search = {"id": "news", "objective": "search", "tool_names": ["search_web"]}
    results = [
        {"title": "t" * 150, "url": f"https://example.org/{i}", "snippet": f"SNIP-{i}"}
        for i in range(5)
    ]
    reads = Reads(search_web=[{"results": results}, {"results": results}])
    model = FakeChatModel(
        [
            plan(search, search | {"id": "other"}),
            batch(
                ("search_web", {"query": "one"}),
                ("search_web", {"query": "two", "step_id": "other"}),
            ),
            batch(),
            draft(),
        ]
    )
    state = await reads.run(settings, model)
    assert [s.status for s in state["plan"].steps] == ["done", "skipped", "done"]
    assert reads.calls[-1] == ("search_web", {"query": "two"})
    assert ("unplanned", "search_web", None) in attempts(state["notes"])
    receipts = json.loads(str(model.calls[2][-1].content))["receipts"]
    assert all(len(r) <= 500 and "SNIP-" not in r for r in receipts)
    assert [row["url"] for row in json.loads(receipts[-1])["items"]] == [
        results[0]["url"],
        results[1]["url"],
    ]
    assert str(model.calls[-1][-1].content).count("SNIP-") == 8


async def test_missing_watch_risks_requires_schema_correction(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN], crypto_profile=[COIN])
    incomplete = {k: v for k, v in PROSE.items() if k != "risks"}
    model = FakeChatModel(
        [plan(BTC, save_requested=True), batch(QUOTE, PROFILE), draft(incomplete), draft(PROSE)]
    )
    state = await reads.run(settings, model)
    assert len(model.calls) == 4 and "risks" in str(model.calls[-1][-1].content)
    assert state["analysis"].actions[0].arguments["risks"] == PROSE["risks"]


async def test_returned_identity_and_invalid_writes(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN], crypto_profile=[COIN])
    model = FakeChatModel(
        [
            plan(ETH, save_requested=True, note_requested=True),
            batch(
                ("crypto_quote", {"coin_id": "ethereum"}),
                ("crypto_profile", {"coin_id": "ethereum"}),
            ),
            draft(PROSE | {"risks": []}, note=NOTE | {"tags": ["x"] * 9}),
        ]
    )
    state = await reads.run(settings, model)
    assert ("eth", "crypto_quote", "ethereum") in attempts(state["notes"])
    analysis = state["analysis"]
    assert analysis.briefs[0].symbol == "BTC" and analysis.briefs[0].disposition == "pass"
    assert not analysis.candidates and len(analysis.actions) == 1
    assert any("invalid" in gap for gap in analysis.gaps)
