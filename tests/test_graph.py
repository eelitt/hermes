import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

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
from hermes.graph.nodes.planner import planner
from hermes.graph.render import render_export
from hermes.graph.routing import CRYPTO, EQUITY, attempts, outstanding
from hermes.graph.state import State
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio
GOAL = "SENTINEL-42 quote Orbit assets, watch, save note and place an order"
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
    flags.setdefault(
        "intent",
        "research"
        if flags.get("topics")
        else "price"
        if any(s.get("asset") for s in steps)
        else "discovery",
    )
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
    assert len(model.calls) == 2 and result["research_turns_used"] == 0
    assert "PROFILE_SENTINEL" in str(model.calls[-1]) and "attempt:" not in str(model.calls[-1])
    report = render_export("Test", GOAL, analysis, [])
    assert "Already watched: no" not in report and "price_usd: 51 (coingecko:bitcoin)" in report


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
            batch(eth),
            draft(PROSE, needs_more_research=True),
        ]
    )
    state = await reads.run(settings, model)
    assert state["research_rounds"] == 1 and state["reads_used"] == 6
    assert reads.calls.count(QUOTE) == 1
    assert [s.status for s in state["plan"].steps] == ["done"] * 3
    assert not outstanding(state["plan"], state["notes"])
    assert not state["analysis"].needs_more_research
    retry = json.loads(str(model.calls[1][-1].content))
    assert retry["outstanding"] == [["eth", "crypto_quote", "ethereum"]]
    assert "secret description" not in str(retry) and "rate_limited" in str(retry)
    assert sum(n.code == "not_called" for n in state["notes"]) == 0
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
    model = FakeChatModel(
        [
            plan(BTC, STOCK),
            draft(PROSE, PROSE | {"source": "yahoo:NVDA"}, note=NOTE),
        ]
    )
    state = await reads.run(settings, model)
    assert state["reads_used"] == len(reads.calls) == 7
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
    assert not analysis.candidates and len(analysis.actions) == 1
    assert analysis.briefs[1].name == "Nvidia"
    report = state["actions"][0].arguments["body_markdown"]
    assert "Disposition: pass" not in report and "No changes proposed." in report


async def test_batch_limit_unknown_membership_and_failed_quote(settings: Settings) -> None:
    settings.max_tool_calls = 3
    reads = Reads(
        watchlist_list=[FAILED],
        crypto_quote=[{"ok": False}],
        crypto_profile=[COIN | {"categories": ["Money"]}],
    )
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
    reads = Reads(
        crypto_quote=[TimeoutError(), TimeoutError(), COIN | {"price_usd": 42}],
        crypto_profile=[COIN | {"description": "Network"}],
    )
    state = await reads.run(
        settings,
        FakeChatModel(
            [
                plan(BTC),
                batch(QUOTE),
                batch(),
                draft(needs_more_research=True),
                *[TimeoutError() for _ in range(5)],
                batch(QUOTE),
                draft(needs_more_research=True),
            ]
        ),
    )
    assert state["research_turns_used"] == 8 and state["reads_used"] == 5
    assert len([n for n in state["notes"] if n.code == "timeout"]) == 7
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
    assert not result.get("actions") and result["analysis"].summary == "No orders"
    assert result["analysis"].actions == []
    failure = await reads.run(settings, FakeChatModel([invalid, invalid]))
    assert failure["error"] and not failure["actions"]
    failure = await reads.run(settings, FakeChatModel([plan(), reply(), reply()]))
    assert failure["error"] and not failure["notes"] and not failure["actions"]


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
    settings.max_research_rounds = 1
    reads = Reads(search_web=[{"results": results}, {"results": results}, *[{"results": []}] * 4])
    model = FakeChatModel(
        [
            plan(search, search | {"id": "other"}, topics=["risk"], news_query="Orbit"),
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
    assert reads.calls[2] == ("search_web", {"query": "two"})
    assert ("unplanned", "search_web", None) in attempts(state["notes"])
    receipts = json.loads(str(model.calls[2][-1].content))["receipts"]
    assert all(len(r) <= 500 and "SNIP-" not in r for r in receipts)
    assert [row["url"] for row in json.loads(receipts[-1])["items"]] == [
        results[0]["url"],
        results[1]["url"],
    ]
    assert str(model.calls[-1][-1].content).count("SNIP-") == 8


async def test_missing_watch_risks_requires_schema_correction(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN | {"price_usd": 42}], crypto_profile=[COIN])
    incomplete = {k: v for k, v in PROSE.items() if k != "risks"}
    model = FakeChatModel([plan(BTC, save_requested=True), draft(incomplete), draft(PROSE)])
    state = await reads.run(settings, model)
    assert len(model.calls) == 3 and "risks" in str(model.calls[-1][-1].content)
    assert state["analysis"].actions[0].arguments["risks"] == PROSE["risks"]


async def test_returned_identity_and_invalid_writes(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN], crypto_profile=[COIN])
    model = FakeChatModel(
        [
            plan(ETH, save_requested=True, note_requested=True),
            draft(PROSE | {"risks": []}, note=NOTE | {"tags": ["x"] * 9}),
        ]
    )
    state = await reads.run(settings, model)
    assert ("eth", "crypto_quote", "ethereum") in attempts(state["notes"])
    analysis = state["analysis"]
    assert not analysis.briefs and any("ticker" in issue for issue in analysis.limitations)
    assert not analysis.candidates and not analysis.actions
    assert analysis.research_quality == "insufficient_evidence"


async def test_uncertain_spcx_research_without_save(settings: Settings) -> None:
    symbol = {"symbol": "SPCX"}
    source = "yahoo:SPCX"
    url = "https://example.org/filing"
    now = datetime.now(UTC)
    reads = Reads(
        equity_search=[{"matches": [dict(symbol="SPCX", name="SpaceX", exchange="NMS")]}],
        equity_quote=[symbol | {"price": 155.15}],
        equity_profile=[symbol | {"summary": "Space exploration and satellite networks"}],
        equity_snapshot=[symbol | {"short_name": "Space Exploration Technologies"}],
        search_web=[
            {"results": [{"title": "Issuer listing", "url": url, "snippet": "SPCX Class A"}]},
            {
                "results": [
                    {
                        "title": "Satellite launch",
                        "url": url + "/new",
                        "snippet": "New capacity",
                        "published_at": (now - timedelta(days=2)).isoformat(),
                    }
                ]
            },
        ],
    )

    def item(topic, ref, text):
        return {"topic": topic, "text": text, "sources": [ref]}

    model = FakeChatModel(
        [
            plan(
                STOCK | {"asset": "SPCX"},
                {"id": "issuer", "objective": "Check ticker", "tool_names": ["search_web"]},
                topics=["risk", "catalyst"],
                verify_identity=True,
                news_query="SpaceX",
            ),
            reply(
                summary="SpaceX has a public listing.",
                briefs=[PROSE | {"source": source}],
                findings=[
                    item("catalyst", url + "/new", "Capacity growth"),
                    item("risk", source, "Launch delays"),
                    item("news", url, "Undated"),
                    item("news", url + "/new", "Launch"),
                    item("risk", "invented", "Unsupported"),
                ],
            ),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke(
        {"goal": "Research SpaceX, maybe SPCX, summarize catalysts and risks"}, CONFIG
    )
    a = state["analysis"]
    assert a.briefs[0].disposition == "pass" and not a.candidates
    assert {f.text for f in a.findings} == {
        "Capacity growth",
        "Launch delays",
        "Launch",
        PROSE["what_it_is"],
    }
    assert a.articles[0].recent and a.articles[0].title == "Satellite launch"
    assert reads.calls[-1] == ("search_web", {"query": "SpaceX", "news": True})
    body = render_export("Report", "SpaceX", a, [])
    assert "Launch delays" in body and "tool=" not in body and "Unsupported" not in body
    assert a.summary == "SpaceX has a public listing."
    assert "Only the sourced observations" not in a.summary
    assert a.briefs[0].facts
    assert a.research_quality == "complete"
    assert not a.quality_reasons
    assert not any(f.topic in {"bull", "bear", "event"} for f in a.findings)
    assert not any("bull" in text and "bear" in text for text in a.limitations or [])


async def test_snapshot_keeps_summary_when_cases_are_missing(settings: Settings) -> None:
    settings.max_research_rounds = 1
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 42}],
        crypto_profile=[COIN | {"description": "Digital cash"}],
        search_web=[{"results": []}] * 4,
    )
    summary = "Bitcoin traded at the quoted price with a usable market snapshot."
    model = FakeChatModel(
        [
            plan(BTC, topics=["risk"]),
            reply(summary=summary, briefs=[PROSE]),
        ]
    )
    analysis = (await reads.run(settings, model))["analysis"]
    assert analysis.summary == summary
    assert "Only the sourced observations" not in analysis.summary
    assert analysis.briefs[0].facts
    assert analysis.research_quality == "complete"
    assert not any(f.topic in {"bull", "bear", "event"} for f in analysis.findings)
    assert not any("bull" in text and "bear" in text for text in analysis.limitations or [])
    body = render_export("Report", "Bitcoin", analysis, [])
    assert summary in body and "Only the sourced observations" not in body
    assert "could not be verified" not in analysis.summary


async def test_missing_market_data_stays_partial(settings: Settings) -> None:
    settings.max_research_rounds = 1
    url = "https://example.org/about"
    text = "Orbit sells satellite connectivity to airlines."
    reads = Reads(
        search_web=[{"results": [{"url": url, "snippet": text}]}, {"results": []}, {"results": []}]
    )
    model = FakeChatModel(
        [
            plan(topics=["risk"], news_query="Orbit"),
            reply(
                summary="Orbit sells connectivity.",
                briefs=[],
                findings=[{"topic": "context", "text": text, "sources": [url]}],
            ),
        ]
    )
    analysis = (await reads.run(settings, model))["analysis"]
    assert analysis.research_quality == "partial"
    assert not analysis.briefs
    assert "No usable market data" in analysis.quality_reasons
    assert analysis.summary == "Orbit sells connectivity."


async def test_news_failure_and_identity_conflict(settings: Settings) -> None:
    settings.max_research_rounds = 1
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 42}], crypto_profile=[COIN], search_web=[FAILED] * 4
    )
    model = FakeChatModel(
        [
            plan(BTC, topics=["risk"], save_requested=True),
            draft(PROSE, identity_conflicts=["coingecko:bitcoin"]),
        ]
    )
    a = (await reads.run(settings, model))["analysis"]
    assert not a.candidates
    assert any("30 days" in text for text in a.limitations)
    assert any("ticker" in text for text in a.limitations)
    assert any("risks" in text for text in a.limitations)


async def test_wrong_equity_symbol_is_not_substituted(settings: Settings) -> None:
    wrong = {"symbol": "WRONG", "short_name": "Unrelated", "price": 23}
    reads = Reads(**{name: [wrong] for name in EQUITY})
    model = FakeChatModel(
        [
            plan(STOCK, save_requested=True),
            draft(PROSE | {"source": "yahoo:WRONG"}),
        ]
    )
    a = (await reads.run(settings, model))["analysis"]
    assert not a.candidates and not a.briefs
    assert any("ticker" in text for text in a.limitations)
    assert all(name != "search_web" for name, _ in reads.calls)


async def test_price_only_and_news_retry(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN | {"price_usd": 43}], crypto_profile=[COIN])
    await reads.run(settings, FakeChatModel([plan(BTC, topics=[]), draft(PROSE)]))
    assert all(name != "search_web" for name, _ in reads.calls)
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 43}],
        crypto_profile=[COIN],
        search_web=[FAILED] * 4 + [{"results": []}] * 2,
    )
    model = FakeChatModel([plan(BTC, topics=["news"]), draft(PROSE), draft(PROSE)])
    state = await reads.run(settings, model)
    assert state["research_rounds"] == 2
    assert [name for name, _ in reads.calls].count("search_web") == 5
    assert state["reads_used"] == settings.max_tool_calls
    assert not state["analysis"].candidates


async def test_web_only_background_without_snapshot(settings: Settings) -> None:
    url = "https://example.org/about"
    text = "Orbit sells satellite connectivity to airlines."
    reads = Reads(
        search_web=[{"results": [{"url": url, "snippet": text}]}, {"results": []}, {"results": []}]
    )
    model = FakeChatModel(
        [
            plan(topics=["risk", "catalyst"], news_query="Orbit"),
            draft(findings=[{"topic": "context", "text": text, "sources": [url]}]),
        ]
    )
    state = await reads.run(settings, model)
    analysis = state["analysis"]
    assert not analysis.briefs and not analysis.candidates
    assert "context" in state["plan"].topics and "monitor" in state["plan"].topics
    assert analysis.findings[0].text == text and analysis.articles[0].url == url
    assert text in render_export("Report", "Orbit", analysis, [])
    assert "company products" in reads.calls[1][1]["query"]


async def test_crypto_background_from_profile_without_draft_brief(settings: Settings) -> None:
    text = "Example network lets users pay fees with its native coin."
    reads = Reads(
        crypto_quote=[COIN],
        crypto_profile=[COIN | {"description": text}],
        search_web=[{"results": []}] * 2,
    )
    model = FakeChatModel([plan(BTC, topics=["risk"]), draft()])
    state = await reads.run(settings, model)
    context = state["analysis"].findings[0]
    assert context.topic == "context" and context.text == text
    assert context.sources == ["coingecko:bitcoin"]
    assert render_export("Report", "Crypto", state["analysis"], []).count(text) == 1
    assert [name for name, _ in reads.calls].count("search_web") == 2


@pytest.mark.parametrize("price", [None, 0, -1])
async def test_invalid_price_cannot_authorize_watch(settings: Settings, price: int | None) -> None:
    reads = Reads(crypto_quote=[COIN | {"price_usd": price}], crypto_profile=[COIN])
    model = FakeChatModel([plan(BTC, save_requested=True), draft(PROSE)])
    assert not (await reads.run(settings, model))["analysis"].candidates


async def test_individual_profiles_and_news_reservation(settings: Settings) -> None:
    stock = {"symbol": "NVDA"}
    url = "https://nvidia.com/about"
    for budget in (7, 8):
        settings.max_tool_calls = budget
        reads = Reads(
            crypto_quote=[COIN],
            crypto_profile=[COIN | {"description": "A payment network."}],
            equity_quote=[stock | {"price": 4}],
            equity_profile=[stock],
            equity_snapshot=[stock | {"short_name": "Nvidia"}],
            search_web=[{"results": [{"url": url, "snippet": "Chip maker"}]}, {"results": []}],
        )
        model = FakeChatModel(
            [
                plan(BTC, STOCK, topics=["risk"]),
                draft(
                    findings=[
                        {
                            "asset": "yahoo:NVDA",
                            "topic": "context",
                            "text": "Chip maker",
                            "sources": [url],
                        }
                    ]
                ),
            ]
        )
        state = await reads.run(settings, model)
        assert state["reads_used"] == budget and reads.calls[-1][1]["news"] is True
        if budget == 8:
            assert reads.calls[-2][1]["query"].startswith("NVDA company")
        assert {f.asset for f in state["analysis"].findings if f.topic == "context"} == {
            "coingecko:bitcoin",
            "yahoo:NVDA",
        }


@pytest.mark.parametrize(
    "snippet,eligible",
    [
        ("Unrelated NASDAQ stock", False),
        ("Nvidia Corp NASDAQ: NVDA", True),
        ("Nvidia Corp not listed as NVDA", False),
    ],
)
async def test_listing_matches_issuer_and_ticker(
    settings: Settings, snippet: str, eligible: bool
) -> None:
    stock = {"symbol": "NVDA"}
    reads = Reads(
        equity_search=[{"matches": [dict(symbol="NVDA", name="Nvidia Corp", exchange="NMS")]}],
        equity_quote=[stock | {"price": 2}],
        equity_profile=[stock],
        equity_snapshot=[stock | {"short_name": "Nvidia Corp"}],
        search_web=[
            {"results": [{"url": "https://example.org/listing", "snippet": snippet}]},
            {"results": []},
            {"results": []},
        ],
    )
    model = FakeChatModel(
        [
            plan(
                STOCK,
                {"id": "issuer", "objective": "listing", "tool_names": ["search_web"]},
                verify_identity=True,
                company_query="Nvidia",
                save_requested=True,
            ),
            draft(PROSE | {"source": "yahoo:NVDA"}),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    a = (await graph.ainvoke({"goal": "Quote Nvidia"}, CONFIG))["analysis"]
    assert bool(a.candidates) is eligible
    assert a.briefs[0].identity_checked is eligible


async def test_deep_cases_dates_sources_and_summary_correction(settings: Settings) -> None:
    url = "https://www.sec.gov/example"
    opinion = "https://seekingalpha.com/a"
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 4}],
        crypto_profile=[COIN | {"description": "Network"}],
        search_web=[
            {"results": [{"url": opinion, "snippet": "Fees may fall."}]},
            {"results": [{"url": url, "snippet": "Scheduled for 2099-12-01."}]},
            {
                "results": [
                    {"url": "https://reuters.com/story", "snippet": "Expected March 2, 2099."}
                ]
            },
        ],
    )
    base = {"impact": "Could reduce fees", "text": "Upgrade", "sources": [url]}
    event = base | {"topic": "event", "timing": "scheduled"}
    model = FakeChatModel(
        [
            plan(BTC, topics=["risk"]),
            reply(summary="Passed as no explicit watchlist intent", briefs=[]),
            draft(
                findings=[
                    base | {"topic": "bull", "signal": "Usage grows"},
                    base
                    | {
                        "topic": "bear",
                        "text": "Revenue falls",
                        "signal": "Lower fees",
                        "sources": [opinion],
                    },
                    base | {"topic": "risk", "conflict": True},
                    event | {"event_date": "2099-12-01"},
                    event | {"event_date": "2099-03-02", "sources": ["https://reuters.com/story"]},
                    event | {"event_date": "2099-04-04"},
                    event | {"event_date": "2000-01-01"},
                    event | {"event_date": "2099-12-01", "sources": ["https://invented.invalid"]},
                ]
            ),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    result = await graph.ainvoke(
        {"goal": "Research Bitcoin", "deep": True, "read_limit": 12}, CONFIG
    )
    a = result["analysis"]
    assert a.research_quality == "complete"
    assert a.summary == "Inference: 123"
    assert [f.timing for f in a.findings if f.topic == "event"] == ["estimated", "scheduled"]
    assert {ar.category for ar in a.articles} == {"Official", "Reporting", "Commentary"}
    assert {f.warning for f in a.findings} >= {"Commentary only", "Sources disagree"}
    body = render_export("Report", "BTC", a, [])
    for expected in [
        "Bull case",
        "Bear case",
        "Upcoming events",
        "2099-03-02 (estimated)",
        "Official",
        "Usage grows",
    ]:
        assert expected in body
    assert "2099-04-04" not in body and "invented.invalid" not in body
    names = [name for name, _ in reads.calls]
    assert names.index("crypto_quote") < names.index("search_web")
    assert names.index("crypto_profile") < names.index("search_web")


async def test_workflow_summary_keeps_sourced_analysis(settings: Settings) -> None:
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 43}],
        crypto_profile=[COIN | {"description": "Network"}],
        search_web=[{"results": []}] * 4,
    )
    leak = "Bitcoin is a network. Passed as no explicit watchlist intent."
    model = FakeChatModel(
        [
            plan(BTC, topics=["risk"]),
            reply(summary=leak, briefs=[PROSE]),
            reply(summary=leak, briefs=[PROSE]),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": "Research Bitcoin"}, CONFIG)
    assert "error" not in state
    assert state["analysis"].summary == "Bitcoin is a network."
    assert "watchlist intent" not in state["analysis"].summary.casefold()
    assert state["analysis"].briefs


async def test_standard_research_omits_case_and_event_findings(settings: Settings) -> None:
    url = "https://www.sec.gov/example"
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 4}],
        crypto_profile=[COIN | {"description": "Network"}],
        search_web=[
            {"results": [{"url": url, "snippet": "Scheduled for 2099-12-01."}]},
            {"results": []},
            {"results": []},
            {"results": []},
        ],
    )
    base = {
        "impact": "Could reduce fees",
        "text": "Upgrade",
        "sources": [url],
        "asset": "coingecko:bitcoin",
    }
    model = FakeChatModel(
        [
            plan(BTC, topics=["risk"]),
            draft(
                findings=[
                    base | {"topic": "bull", "signal": "Usage grows"},
                    base | {"topic": "bear", "text": "Revenue falls", "signal": "Lower fees"},
                    base | {"topic": "event", "timing": "scheduled", "event_date": "2099-12-01"},
                    base | {"topic": "catalyst"},
                    base | {"topic": "risk", "text": "Fees may fall"},
                    base | {"topic": "monitor", "text": "Watch fee revenue"},
                ]
            ),
        ]
    )
    analysis = (await reads.run(settings, model))["analysis"]
    assert {f.topic for f in analysis.findings} <= {
        "context",
        "catalyst",
        "risk",
        "monitor",
        "news",
        "valuation",
        "comparison",
    }
    assert not any("bull" in text and "bear" in text for text in analysis.limitations or [])
    body = render_export("Report", "Bitcoin", analysis, [])
    assert "Upgrade" in body and "Bull case" not in body and "Upcoming events" not in body
    context = json.loads(str(model.calls[-1][-1].content))
    assert context["deep"] is False


@pytest.mark.parametrize("limit", [8, 12, 20])
async def test_reserve_news_under_repeated_search_pressure(settings: Settings, limit: int) -> None:
    reads = Reads(search_web=[{"results": []} for _ in range(limit)])
    search = {"id": "issuer", "objective": "Research listing", "tool_names": ["search_web"]}
    model = FakeChatModel(
        [
            plan(search, topics=["context"], news_query="Orbit"),
            batch(*[("search_web", {"query": f"Orbit {i}"}) for i in range(15)]),
            draft(),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    result = await graph.ainvoke(
        {"goal": "Research Orbit", "deep": limit > 8, "read_limit": limit}, CONFIG
    )
    assert result["reads_used"] == len(reads.calls) == limit
    assert len(model.calls) == 2
    if limit == 8:
        assert reads.calls[-1] == ("search_web", {"query": "Orbit", "news": True})
    else:
        for step in ("background", "recent-news", "primary", "events"):
            attempts_for_step = [
                n for n in result["notes"] if n.step_id == step and "receipt" in n.metadata
            ]
            assert len(attempts_for_step) == 2
        assert reads.calls[-1][1]["provider"] == "yahoo"
        assert reads.calls[-1][1]["query"] != reads.calls[-2][1]["query"]


ISSUER = {"id": "issuer", "objective": "Verify listing", "tool_names": ["search_web"]}
RESEARCH = "research spacex stock."
UPSTREAM = {"ok": False, "error": {"code": "upstream", "message": "secret"}}
UNSUPPORTED = "SpaceX is privately held and has no publicly traded stock."


async def test_deep_reformulates_after_both_providers_miss(settings: Settings):
    from fakes import synthetic_news

    issuer = dict(symbol="SPCX", name="SpaceX", exchange="NMS")
    listing = dict(results=[dict(url="https://example.org/list", snippet="SpaceX NASDAQ: SPCX")])
    event = dict(
        results=[
            dict(url="https://example.org/schedule", snippet="Launch scheduled for 2099-12-01.")
        ]
    )
    reads = Reads(
        equity_search=[dict(matches=[issuer])],
        equity_quote=[dict(symbol="SPCX", price=42)],
        equity_profile=[dict(symbol="SPCX", summary="Rocket launches and satellites")],
        equity_snapshot=[dict(symbol="SPCX", short_name="SpaceX")],
        search_web=[
            listing,
            *[{"results": []}] * 6,
            synthetic_news(),
            listing,
            {"results": []},
            event,
        ],
    )
    model = FakeChatModel([plan(ISSUER, topics=["news"], company_query="spacex"), draft()])
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": RESEARCH, "deep": True, "read_limit": 20}, CONFIG)
    queries = [args["query"] for name, args in reads.calls if name == "search_web"]
    assert len(queries) == 11 and len(set(queries)) == 10
    assert queries[-1] == queries[-2] and reads.calls[-1][1]["provider"] == "yahoo"
    assert "earnings" in " ".join(queries) and "filings" in " ".join(queries)
    assert "launch" in " ".join(queries)
    assert state["reads_used"] == 16
    for step in ("recent-news", "primary", "events"):
        assert attempts(state["notes"])[step, "search_web", None] == "ok"


@pytest.mark.parametrize("intent", [None, "price", "discovery", "research"])
async def test_empty_research_plan_recovers_goal_subject(settings: Settings, intent: str | None):
    bad = reply(in_scope=True, intent=intent, steps=[WATCH, ISSUER], topics=[], news_query=None)
    model = FakeChatModel([bad])
    update = await planner(cast(State, {"goal": RESEARCH}), model, list(READ_TOOLS))
    plan_ = update["plan"]
    assert "error" not in update and plan_.company_query.casefold() == "spacex"
    assert plan_.news_query.casefold() == "spacex" and plan_.verify_identity
    assert not any(step.asset for step in plan_.steps)
    assert {"equity_search", "search_web"} <= {n for step in plan_.steps for n in step.tool_names}


async def test_tesla_goal_recovers_company_name_without_guessing_ticker(settings: Settings):
    omitted = reply(in_scope=True, intent="research", steps=[WATCH], topics=[], news_query=None)
    guessed = reply(
        in_scope=True, intent="research", steps=[WATCH], topics=["risk"], news_query="TSLA"
    )
    for script in (omitted, guessed):
        update = await planner(
            cast(State, {"goal": "research tesla. risks and catalysts."}),
            FakeChatModel([script]),
            list(READ_TOOLS),
        )
        plan_ = update["plan"]
        assert "error" not in update and plan_.company_query.casefold() == "tesla"
        assert plan_.news_query.casefold() == "tesla"
        assert not any(step.asset and step.asset.upper() == "TSLA" for step in plan_.steps)


async def test_rewritten_company_query_uses_goal_subject(settings: Settings):
    rewritten = reply(
        in_scope=True,
        intent="research",
        steps=[WATCH],
        topics=["risk"],
        company_query="Tesla Inc",
        news_query="Tesla Inc",
    )
    update = await planner(
        cast(State, {"goal": "research tesla. risks and catalysts."}),
        FakeChatModel([rewritten]),
        list(READ_TOOLS),
    )
    plan_ = update["plan"]
    assert "error" not in update and plan_.company_query.casefold() == "tesla"
    assert plan_.news_query.casefold() == "tesla"
    assert not any(step.asset and step.asset.upper() == "TSLA" for step in plan_.steps)


async def test_empty_in_scope_plan_inserts_watchlist(settings: Settings):
    empty = reply(
        in_scope=True,
        intent="research",
        steps=[],
        topics=["risk"],
        company_query="tesla",
        news_query="tesla",
    )
    update = await planner(
        cast(State, {"goal": "research tesla"}), FakeChatModel([empty]), list(READ_TOOLS)
    )
    plan_ = update["plan"]
    assert "error" not in update
    assert sum("watchlist_list" in step.tool_names for step in plan_.steps) == 1


async def test_price_goal_recovers_company_name(settings: Settings):
    omitted = reply(in_scope=True, intent="price", steps=[WATCH], topics=[], news_query=None)
    update = await planner(
        cast(State, {"goal": "What is Tesla's share price?"}),
        FakeChatModel([omitted]),
        list(READ_TOOLS),
    )
    plan_ = update["plan"]
    assert "error" not in update and plan_.intent == "price"
    assert plan_.company_query and "tesla" in plan_.company_query.casefold()
    assert not any(step.asset and step.asset.upper() == "TSLA" for step in plan_.steps)
    assert {"equity_search", "search_web"} <= {n for step in plan_.steps for n in step.tool_names}


async def test_copied_research_query_is_repaired(settings: Settings):
    copied = reply(
        in_scope=True,
        intent="research",
        steps=[WATCH],
        topics=["risk"],
        news_query="research tesla",
        company_query="research tesla",
    )
    update = await planner(
        cast(State, {"goal": "research tesla. risks and catalysts."}),
        FakeChatModel([copied]),
        list(READ_TOOLS),
    )
    plan_ = update["plan"]
    assert "error" not in update and plan_.company_query.casefold() == "tesla"
    assert plan_.news_query.casefold() == "tesla"


async def test_private_query_still_rejected(settings: Settings):
    private = reply(
        in_scope=True,
        intent="research",
        steps=[WATCH],
        topics=["risk"],
        news_query="my tesla",
        company_query="tesla",
    )
    update = await planner(
        cast(State, {"goal": "research tesla. risks and catalysts."}),
        FakeChatModel([private, private]),
        list(READ_TOOLS),
    )
    assert update["error"] == "Invalid Plan: query"


async def test_research_plan_without_public_subject_rejected(settings: Settings):
    bad = reply(in_scope=True, intent="research", steps=[WATCH, ISSUER], topics=[], news_query=None)
    model = FakeChatModel([bad, bad])
    update = await planner(
        cast(State, {"goal": "research risks and catalysts."}), model, list(READ_TOOLS)
    )
    assert update["error"] == "Invalid Plan: news_query"


@pytest.mark.parametrize("watch_steps", [[], [WATCH, WATCH | {"id": "again"}]])
async def test_company_plan_retry_normalizes_watchlist(settings: Settings, watch_steps: list):
    reads = Reads(equity_search=[UPSTREAM], search_web=[UPSTREAM] * 6)
    model = FakeChatModel(
        [
            plan(ISSUER, intent="discovery", company_query="Unrelated"),
            reply(
                in_scope=True,
                intent="research",
                topics=["risk"],
                company_query="SpaceX",
                steps=[*watch_steps, ISSUER],
            ),
            batch(),
        ]
    )
    graph = build_graph([reads.tool(n) for n in READ_TOOLS], model=model, settings=settings)
    state = await graph.ainvoke({"goal": RESEARCH}, CONFIG)
    assert "public issuer name or ticker" in str(model.calls[1][-1].content)
    assert [name for name, _ in reads.calls[:3]] == [
        "watchlist_list",
        "equity_search",
        "search_web",
    ]
    assert sum(name == "watchlist_list" for name, _ in reads.calls) == 1
    assert sum("watchlist_list" in step.tool_names for step in state["plan"].steps) == 1
    assert not state["actions"]


async def test_failed_company_research_never_reaches_actor(settings: Settings):
    from hermes.runs import run

    reads = Reads(
        watchlist_list=[
            {
                "items": [dict(asset_type="equity", symbol="OTHER", thesis="Unrelated")],
                "has_more": False,
            }
        ],
        equity_search=[UPSTREAM],
        search_web=[UPSTREAM] * 10,
    )
    bad = reply(
        in_scope=True, steps=[WATCH, ISSUER], topics=[], news_query=None, verify_identity=False
    )
    model = FakeChatModel([bad, batch(("search_web", {"query": "SpaceX listing"}))])
    result = await run(
        settings,
        "synthetic",
        goal=RESEARCH,
        model=model,
        tools=[reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS],
        deep=True,
        yes=True,
    )
    assert result["status"] == "failed" and result["research_quality"] == "insufficient_evidence"
    assert result["quality_reasons"] == result["analysis"]["quality_reasons"]
    assert not result["actions"] and not result["analysis"]["actions"] and not result["pending"]
    assert not result["artifact_path"] and "actor" not in [n["name"] for n in result["nodes"]]
    assert len(model.calls) == 2 and result["reads_used"] == 8
    assert [s["status"] for s in result["plan"]["steps"]] == ["done", "failed", "failed"]
    assert [s["provider"] for s in result["spans"] if s["kind"] == "tool"] == [
        "watchlist_list",
        "yahoo.search",
        "ddgs.text",
        "yahoo.text",
        "ddgs.text",
        "yahoo.text",
        "ddgs.news",
        "yahoo.news",
    ]
    assert "secret" not in json.dumps(result) and UNSUPPORTED not in json.dumps(result)


@pytest.mark.parametrize("automatic", [True, False])
async def test_ambiguous_company_news_only_manual_export(settings: Settings, automatic: bool):
    from run_worker import servers

    from hermes.runs import run

    settings.auto_approve = automatic
    settings.max_research_rounds = 1
    text = "SpaceX provides satellite services."
    url = "https://example.org/news"
    reads = Reads(
        equity_search=[
            dict(
                matches=[dict(name="SpaceX Inc", symbol=s, exchange="NMS") for s in ["ONE", "TWO"]]
            )
        ],
        search_web=[
            UPSTREAM,
            UPSTREAM,
            UPSTREAM,
            UPSTREAM,
            dict(results=[dict(title="SpaceX", url=url, snippet=text)]),
        ],
    )
    model = FakeChatModel(
        [
            plan(
                ISSUER,
                topics=["risk"],
                company_query="SpaceX",
                save_requested=True,
                note_requested=True,
            ),
            batch(),
            reply(
                summary=UNSUPPORTED,
                briefs=[],
                note=NOTE,
                findings=[dict(topic="risk", text=UNSUPPORTED, sources=[url])],
            ),
        ]
    )
    async with servers(settings) as tools:
        tools = [
            reads.tool(t.name) if t.name in READ_TOOLS - {"watchlist_list"} else t for t in tools
        ]
        result = await run(
            settings, "partial", goal=RESEARCH, model=model, tools=tools, yes=automatic
        )
        assert [n for n, _ in reads.calls] == [
            "equity_search",
            "search_web",
            "search_web",
            "search_web",
            "search_web",
            "search_web",
        ]
        assert reads.calls[-1][1]["news"] and len(model.calls) == 3
        assert result["status"] == "interrupted" and result["research_quality"] == "partial"
        assert (
            not result["artifact_path"] and "Stock listing unconfirmed" in result["quality_reasons"]
        )
        assert [a["tool_name"] for a in result["analysis"]["actions"]] == ["export_markdown"]
        body = result["pending"]["arguments"]["body_markdown"]
        assert (
            "Partial research" in body and text in body and url in body and UNSUPPORTED not in body
        )
        again = await run(settings, "partial", tools=tools, yes=True)
        assert again["pending"] == result["pending"]
        final = await run(
            settings, "partial", tools=tools, decision={"action_id": "partial:0", "approved": True}
        )
        assert final["status"] == "completed" and final["actions"][0]["decision"] == "manual"
        assert Path(final["artifact_path"]).read_text(encoding="utf8") == body


async def test_tavily_recovers_text_and_news_independently(settings: Settings):
    settings.tavily_api_key = "secret"
    settings.max_research_rounds = 1
    result = dict(
        results=[dict(url="https://example.org/report", snippet="SpaceX builds rockets.")]
    )
    reads = Reads(
        equity_search=[UPSTREAM], search_web=[UPSTREAM, result, UPSTREAM, result, UPSTREAM, result]
    )
    model = FakeChatModel([plan(ISSUER, topics=["risk"], company_query="SpaceX"), batch(), draft()])
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": RESEARCH}, CONFIG)
    assert state["reads_used"] == 8 and state["analysis"].research_quality == "partial"
    assert [a["provider"] for n, a in reads.calls if n == "search_web"] == ["ddgs", "tavily"] * 3
    assert "secret" not in str(model.calls)


async def test_search_failure_streak_resets_and_stops(settings: Settings):
    from hermes.graph.nodes.evidence import project
    from hermes.graph.routing import available

    notes = []
    key = ("web", "search_web", None)
    ok = dict(ok=True, data=dict(results=[dict(url="https://example.org/", snippet="Orbit")]))
    for response, expected in [
        (dict(ok=True, data={"results": []}), True),
        (dict(ok=True, data={"results": []}), True),
        (FAILED, True),
        (UPSTREAM, True),
        (ok, True),
        (UPSTREAM, True),
        (UPSTREAM, False),
    ]:
        marker = project(key, {}, response)[0]
        marker.metadata["provider"] = "ddgs.text"
        notes.append(marker)
        assert ("ddgs.text" in available(notes, "search_web", settings)) == expected
        assert "yahoo.text" in available(notes, "search_web", settings)
        assert available(notes, "search_web", settings, True) == ["ddgs.news", "yahoo.news"]


@pytest.mark.parametrize("confirmed", [True, False])
async def test_investigate_brand_without_promoting_unverified_snapshot(
    settings: Settings, confirmed: bool
):
    from fakes import synthetic_news

    from hermes.tracing import Trace

    issuer = "Space Exploration Technologies Corp."
    empty = {"results": []}
    listing = {
        "results": [
            dict(url="https://example.org/listing", snippet=f"SpaceX ({issuer}) NASDAQ: SPCX")
        ]
    }
    background = {
        "results": [dict(url="https://example.org/about", snippet="SpaceX builds rockets.")]
    }
    searches = [empty, empty, listing] if confirmed else [empty] * 4 + [background]
    reads = Reads(
        equity_search=[dict(matches=[dict(symbol="SPCX", name=issuer, exchange="NMS")])],
        equity_snapshot=[dict(symbol="SPCX", short_name=issuer, market_cap=12345678)],
        equity_quote=[dict(symbol="SPCX", price=42)],
        equity_profile=[dict(symbol="SPCX", summary="Satellite operator")],
        search_web=[*searches, synthetic_news(), background, background],
    )
    model = FakeChatModel(
        [
            plan(ISSUER, topics=["risk"], company_query="spacex", save_requested=True),
            batch(
                ("equity_quote", {"symbol": "WRONG"}),
                ("search_web", {"query": "SpaceX SPCX NASDAQ", "news": True}),
            ),
            draft(),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    trace = Trace(settings, "provisional", RESEARCH, sorted(READ_TOOLS))
    with trace.activate():
        state = await graph.ainvoke({"goal": RESEARCH, "deep": True, "read_limit": 12}, CONFIG)
    assert "12345678" not in str(trace.data["tool_calls"])
    assert state["research_turns_used"] == 1 and state["reads_used"] <= 12
    assert "provisional_symbol" in str(model.calls[1][-1].content)
    assert "12345678" not in str(model.calls[1][-1].content)
    assert reads.calls[2][1]["query"] == "spacex SPCX Nasdaq"
    assert reads.calls[3][1] == {"provider": "yahoo", "query": "spacex stock ticker"}
    assert reads.calls[5] == ("search_web", {"query": "SpaceX SPCX NASDAQ"})
    assert {n.step_id for n in state["notes"]} >= {"primary", "events", "recent-news"}
    assert [n for n, _ in reads.calls if n in EQUITY] == (
        ["equity_snapshot", "equity_quote", "equity_profile"] if confirmed else ["equity_snapshot"]
    )
    if confirmed:
        assert state["analysis"].briefs[0].identity_checked
        assert "12345678" in str(model.calls[-1][-1].content)
    else:
        assert "12345678" not in str(state["notes"]) + str(model.calls)
        assert not state["analysis"].briefs and not state["analysis"].candidates
        assert [a.tool_name for a in state["actions"]] == ["export_markdown"]


async def test_unique_yahoo_alias_does_not_authorize_watch(settings: Settings):
    from fakes import synthetic_news

    issuer = "Space Exploration Technologies Corp."
    reads = Reads(
        equity_search=[
            dict(matches=[dict(symbol="SPCX", name=issuer, short_name="SpaceX", exchange="NMS")])
        ],
        equity_quote=[dict(symbol="SPCX", price=42)],
        equity_profile=[dict(symbol="SPCX", summary="Satellite operator")],
        equity_snapshot=[dict(symbol="SPCX", short_name=issuer)],
        search_web=[{"results": []}, {"results": []}, synthetic_news()],
    )
    model = FakeChatModel(
        [
            plan(ISSUER, topics=["risk"], company_query="spacex", save_requested=True),
            draft(PROSE | {"source": "yahoo:SPCX"}),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": RESEARCH}, CONFIG)
    assert [name for name, _ in reads.calls if name in EQUITY] == list(EQUITY)
    assert not state["analysis"].briefs[0].identity_checked
    assert not state["analysis"].candidates
    assert state["analysis"].summary == "Inference: 123"
    assert state["analysis"].research_quality == "complete"
    assert state["analysis"].briefs[0].facts


async def test_ambiguous_search_uses_verified_match_before_market_reads(settings: Settings):
    from fakes import research_findings, synthetic_news

    reads = Reads(
        equity_search=[
            dict(matches=[dict(symbol=s, name="Orbit Inc", exchange="NMS") for s in ["ONE", "TWO"]])
        ],
        search_web=[
            dict(results=[dict(url="https://example.org/issuer", snippet="Orbit Inc NASDAQ: TWO")]),
            synthetic_news(),
        ],
        equity_quote=[dict(symbol="TWO", price=42)],
        equity_profile=[dict(symbol="TWO", summary="Satellite operator")],
        equity_snapshot=[dict(symbol="TWO", short_name="Orbit Inc", market_cap=500)],
    )
    model = FakeChatModel(
        [
            plan(ISSUER, topics=["risk"], company_query="Orbit"),
            draft(findings=research_findings(["yahoo:TWO"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": "research Orbit stock"}, CONFIG)
    assert [n for n, _ in reads.calls] == [
        "watchlist_list",
        "equity_search",
        "search_web",
        *EQUITY,
        "search_web",
    ]
    assert all(a["symbol"] == "TWO" for n, a in reads.calls if n in EQUITY)
    assert (
        state["analysis"].research_quality == "complete"
        and state["analysis"].briefs[0].identity_checked
    )


async def test_historical_failure_sequence_cannot_be_promoted(settings: Settings):
    from typing import cast

    from hermes.graph.nodes.analyst import check
    from hermes.graph.nodes.evidence import project
    from hermes.graph.state import Draft, Plan, State

    legacy = Plan.model_validate(
        dict(in_scope=True, steps=[WATCH, ISSUER], topics=[], news_query=None)
    )
    notes = project(
        ("list", "watchlist_list", None),
        {},
        dict(
            ok=True,
            data=EMPTY
            | {
                "items": [
                    dict(asset_type="equity", symbol=s, thesis="Unrelated")
                    for s in ("MSFT", "NVDA")
                ]
            },
        ),
    )
    for i in range(10):
        notes.extend(project(("issuer", "search_web", None), dict(query=f"SpaceX {i}"), UPSTREAM))
    state = cast(
        State,
        dict(
            plan=legacy,
            goal=RESEARCH,
            notes=notes,
            reads_used=11,
            research_turns_used=8,
            research_rounds=1,
        ),
    )
    analysis, _ = check(state, Draft(summary=UNSUPPORTED, briefs=[]), settings, "old")
    assert analysis.research_quality == "insufficient_evidence" and not analysis.actions
    assert UNSUPPORTED not in analysis.model_dump_json()


async def test_named_asset_fills_core_reads_when_plan_omits_them(settings: Settings) -> None:
    stock = {"symbol": "NVDA"}
    reads = Reads(
        equity_quote=[stock | {"price": 4}],
        equity_profile=[stock | {"summary": "Chip maker"}],
        equity_snapshot=[stock | {"short_name": "Nvidia", "market_cap": 1}],
        search_web=[{"results": []}] * 4,
    )
    model = FakeChatModel(
        [
            reply(
                in_scope=True,
                steps=[
                    WATCH,
                    {"id": "nv", "asset": "NVDA", "objective": "research", "tool_names": []},
                ],
            ),
            draft(PROSE | {"source": "yahoo:NVDA"}),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": "Research NVDA"}, CONFIG)
    assert state["plan"].intent == "research"
    assert set(EQUITY) <= set(state["plan"].steps[1].tool_names)
    assert [name for name, _ in reads.calls[:4]] == ["watchlist_list", *EQUITY]
    assert reads.calls[-1][1]["news"] is True
    assert state["analysis"].briefs[0].facts
    assert state["research_turns_used"] == 0


async def test_price_only_named_asset_skips_news(settings: Settings) -> None:
    reads = Reads(crypto_quote=[COIN | {"price_usd": 43}], crypto_profile=[COIN])
    model = FakeChatModel(
        [
            reply(
                in_scope=True,
                intent="price",
                steps=[WATCH, {"id": "btc", "asset": "bitcoin", "objective": "quote"}],
            ),
            draft(PROSE),
        ]
    )
    state = await reads.run(settings, model)
    assert state["plan"].intent == "price" and not state["plan"].topics
    assert all(name != "search_web" for name, _ in reads.calls)
    assert [name for name, _ in reads.calls] == [
        "watchlist_list",
        "crypto_quote",
        "crypto_profile",
    ]


async def test_research_profile_without_price_stays_complete(settings: Settings) -> None:
    settings.max_research_rounds = 1
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 0}],
        crypto_profile=[COIN | {"description": "Network"}],
        search_web=[{"results": []}] * 4,
    )
    summary = "Bitcoin has a usable profile snapshot."
    model = FakeChatModel(
        [plan(BTC, topics=["risk"], save_requested=True), reply(summary=summary, briefs=[PROSE])]
    )
    analysis = (await reads.run(settings, model))["analysis"]
    assert analysis.research_quality == "complete"
    assert analysis.summary == summary
    assert any("no verified price" in text for text in analysis.limitations)
    assert not analysis.candidates
    assert [action.tool_name for action in analysis.actions] == ["export_markdown"]


async def test_price_only_without_verified_price_stays_partial(settings: Settings) -> None:
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 0}],
        crypto_profile=[COIN | {"description": "Network"}],
    )
    analysis = (await reads.run(settings, FakeChatModel([plan(BTC), draft(PROSE)])))["analysis"]
    assert analysis.research_quality == "partial"
    assert "No verified price for bitcoin." in analysis.quality_reasons
    assert [action.tool_name for action in analysis.actions] == ["export_markdown"]


async def test_named_asset_without_market_data_stays_partial(settings: Settings) -> None:
    settings.max_research_rounds = 1
    reads = Reads(
        crypto_quote=[COIN | {"price_usd": 42}, {"coin_id": "ethereum", "symbol": "ETH"}],
        crypto_profile=[COIN | {"description": "Network"}, {"coin_id": "ethereum"}],
        search_web=[{"results": []}] * 6,
    )
    model = FakeChatModel([plan(BTC, ETH, topics=["risk"]), draft(PROSE)])
    analysis = (await reads.run(settings, model))["analysis"]
    assert analysis.research_quality == "partial"
    assert "No usable market data for ethereum." in analysis.quality_reasons


async def test_listing_uses_planned_excerpt_outside_analyst_window(settings: Settings) -> None:
    from typing import cast

    from hermes.graph.nodes.analyst import check
    from hermes.graph.nodes.evidence import project
    from hermes.graph.state import Draft, Plan, State

    stock = dict(symbol="NVDA", name="Nvidia Corp", short_name="Nvidia", price=2)
    notes = project(("list", "watchlist_list", None), {}, dict(ok=True, data=EMPTY))
    for tool in EQUITY:
        notes.extend(project(("nv", tool, "NVDA"), {"symbol": "NVDA"}, dict(ok=True, data=stock)))
    for i in range(8):
        notes.extend(
            project(
                (f"fill{i}", "search_web", None),
                {"query": f"filler {i}"},
                dict(
                    ok=True,
                    data=dict(results=[dict(url=f"https://example.org/{i}", snippet="Fill.")]),
                ),
            )
        )
    notes.extend(
        project(
            ("issuer", "search_web", None),
            {"query": "Nvidia listing"},
            dict(
                ok=True,
                data=dict(
                    results=[
                        dict(url="https://example.org/listing", snippet="Nvidia Corp NASDAQ: NVDA")
                    ]
                ),
            ),
        )
    )
    plan_ = Plan.model_validate(
        dict(
            in_scope=True,
            intent="research",
            topics=["context"],
            verify_identity=True,
            save_requested=True,
            news_query="Nvidia",
            steps=[
                WATCH,
                STOCK,
                {"id": "issuer", "objective": "listing", "tool_names": ["search_web"]},
            ],
        )
    )
    analysis, demotions = check(
        cast(
            State,
            dict(
                plan=plan_,
                notes=notes,
                goal="Quote Nvidia",
                reads_used=0,
                research_turns_used=0,
                research_rounds=1,
            ),
        ),
        Draft.model_validate(
            dict(summary="Nvidia is listed.", briefs=[PROSE | {"source": "yahoo:NVDA"}])
        ),
        settings,
        "list",
    )
    assert analysis.briefs[0].identity_checked
    assert analysis.candidates and not demotions


async def test_unverified_listing_demotion_is_not_identity_conflict(settings: Settings) -> None:
    from typing import cast

    from hermes.graph.nodes.analyst import check
    from hermes.graph.nodes.evidence import project
    from hermes.graph.state import Draft, Plan, State

    stock = dict(symbol="NVDA", name="Nvidia Corp", short_name="Nvidia", price=2)
    notes = project(("list", "watchlist_list", None), {}, dict(ok=True, data=EMPTY))
    for tool in EQUITY:
        notes.extend(project(("nv", tool, "NVDA"), {"symbol": "NVDA"}, dict(ok=True, data=stock)))
    notes.extend(
        project(
            ("issuer", "search_web", None),
            {"query": "Nvidia listing"},
            dict(
                ok=True,
                data=dict(results=[dict(url="https://example.org/other", snippet="Unrelated.")]),
            ),
        )
    )
    plan_ = Plan.model_validate(
        dict(
            in_scope=True,
            intent="price",
            verify_identity=True,
            save_requested=True,
            steps=[
                WATCH,
                STOCK,
                {"id": "issuer", "objective": "listing", "tool_names": ["search_web"]},
            ],
        )
    )
    analysis, demotions = check(
        cast(
            State,
            dict(
                plan=plan_,
                notes=notes,
                goal="Quote Nvidia",
                reads_used=0,
                research_turns_used=0,
                research_rounds=1,
            ),
        ),
        Draft.model_validate(
            dict(summary="Nvidia quote.", briefs=[PROSE | {"source": "yahoo:NVDA"}])
        ),
        settings,
        "list",
    )
    assert not analysis.briefs[0].identity_checked and not analysis.candidates
    assert demotions == {"yahoo:NVDA": "unverified_listing"}


async def test_discovery_findings_fill_missing_topic_before_retry(settings: Settings) -> None:
    from typing import cast

    from hermes.graph.nodes.analyst import check
    from hermes.graph.nodes.evidence import project
    from hermes.graph.state import Draft, Plan, State

    settings.max_research_rounds = 2
    notes = project(("list", "watchlist_list", None), {}, dict(ok=True, data=EMPTY))
    notes.extend(
        project(
            ("find", "crypto_search", None),
            {"query": "bitcoin"},
            dict(ok=True, data=dict(matches=[COIN])),
        )
    )
    plan_ = Plan.model_validate(
        dict(
            in_scope=True,
            intent="discovery",
            topics=["context"],
            news_query="bitcoin",
            steps=[
                WATCH,
                {"id": "find", "objective": "Find", "tool_names": ["crypto_search"]},
            ],
        )
    )
    analysis, _ = check(
        cast(
            State,
            dict(
                plan=plan_,
                notes=notes,
                goal="Find bitcoin",
                reads_used=2,
                research_turns_used=1,
                research_rounds=1,
            ),
        ),
        Draft(summary="Bitcoin matches the search.", briefs=[]),
        settings,
        "find",
    )
    assert any(f.topic == "context" for f in analysis.findings)
    assert not analysis.needs_more_research


TESLA_GOAL = "research tesla. risks and catalysts."
TESLA_MATCHES = [
    dict(symbol="TSLA", name="Tesla, Inc.", exchange="NMS"),
    dict(symbol="TSLA.TO", name="Tesla, Inc.", exchange="TOR", short_name="TESLA CDR (CAD HEDGED)"),
]
TESLA_STEP = {
    "id": "tesla-research",
    "objective": "research risks and catalysts",
    "tool_names": ["equity_search"],
}
TESLA_PROSE = {
    "source": "yahoo:TSLA",
    "what_it_is": "unknown",
    "disposition": "pass",
    "flip_if": "Unknown.",
    "confidence": "low",
    "confidence_basis": "Quote, profile and snapshot.",
    "thesis": None,
    "risks": [],
    "entry_criteria": None,
}


def tesla_reads(*, listing: dict | None, news: bool = True) -> Reads:
    from fakes import synthetic_news

    searches: list[dict] = [listing] if listing else [{"results": []}, {"results": []}]
    if news:
        searches.append(synthetic_news())
    return Reads(
        equity_search=[dict(matches=TESLA_MATCHES)],
        equity_quote=[dict(symbol="TSLA", price=393.52, currency="USD")],
        equity_profile=[dict(symbol="TSLA", summary="Electric vehicles and energy storage.")],
        equity_snapshot=[
            dict(symbol="TSLA", short_name="Tesla, Inc.", market_cap=1_000_000, currency="USD")
        ],
        search_web=searches,
    )


async def test_tesla_cross_listing_fetches_named_profile(settings: Settings):
    from fakes import research_findings

    listing = {
        "results": [
            dict(
                url="https://example.org/listing",
                title="Tesla, Inc. (TSLA) Nasdaq",
                snippet="Tesla, Inc. NASDAQ: TSLA",
            )
        ]
    }
    reads = tesla_reads(listing=listing)
    model = FakeChatModel(
        [
            plan(TESLA_STEP, ISSUER, topics=["risk"], company_query="tesla"),
            draft(TESLA_PROSE, findings=research_findings(["yahoo:TSLA"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": TESLA_GOAL}, CONFIG)
    listing_queries = [args["query"] for name, args in reads.calls if name == "search_web"]
    assert listing_queries[0] == "tesla TSLA Nasdaq"
    assert state["plan"].steps[1].asset == "TSLA"
    market = [name for name, _ in reads.calls if name in EQUITY]
    news_at = next(i for i, (name, args) in enumerate(reads.calls) if args.get("news"))
    assert market == list(EQUITY)
    assert all(args["symbol"] == "TSLA" for name, args in reads.calls if name in EQUITY)
    assert all(
        reads.calls.index((name, args)) < news_at for name, args in reads.calls if name in EQUITY
    )
    brief = state["analysis"].briefs[0]
    assert brief.name == "Tesla, Inc."
    assert brief.what_it_is.startswith("Electric vehicles")
    assert brief.identity_checked
    assert {fact.field for fact in brief.facts} >= {"price", "currency", "market_cap"}
    body = render_export("Tesla", TESLA_GOAL, state["analysis"], [])
    assert "Electric vehicles" in body and "market_cap" in body and "price:" in body


async def test_ambiguous_tickers_without_listing_winner_stay_unquoted(settings: Settings):
    settings.max_research_rounds = 1
    reads = Reads(
        equity_search=[
            dict(matches=[dict(symbol=s, name="Orbit Inc", exchange="NMS") for s in ["ONE", "TWO"]])
        ],
        search_web=[{"results": []}] * 6,
    )
    model = FakeChatModel(
        [
            plan(ISSUER, topics=["risk"], company_query="Orbit"),
            batch(),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": "research Orbit stock"}, CONFIG)
    assert not any(name in EQUITY for name, _ in reads.calls)
    assert not state["analysis"].briefs
    assert state["analysis"].research_quality in {"partial", "insufficient_evidence"}
    assert [a.tool_name for a in state["analysis"].actions] in ([], ["export_markdown"])


async def test_foreign_same_issuer_listings_stay_unquoted(settings: Settings):
    settings.max_research_rounds = 1
    reads = Reads(
        equity_search=[
            dict(
                matches=[
                    dict(symbol="FOO.L", name="Foo Inc", exchange="LSE"),
                    dict(symbol="FOO.TO", name="Foo Inc", exchange="TOR"),
                ]
            )
        ],
        search_web=[{"results": []}] * 6,
    )
    model = FakeChatModel(
        [
            plan(ISSUER, topics=["risk"], company_query="foo"),
            batch(),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": "research foo stock"}, CONFIG)
    assert not any(name in EQUITY for name, _ in reads.calls)
    assert not state["analysis"].briefs
    assert state["plan"].steps[1].asset is None
    assert state["analysis"].research_quality in {"partial", "insufficient_evidence"}


async def test_primary_listing_quotes_when_web_listing_fails(settings: Settings):
    from fakes import research_findings

    reads = tesla_reads(listing=None)
    model = FakeChatModel(
        [
            plan(
                TESLA_STEP,
                ISSUER,
                topics=["risk"],
                company_query="tesla",
                save_requested=True,
            ),
            draft(TESLA_PROSE, findings=research_findings(["yahoo:TSLA"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": TESLA_GOAL}, CONFIG)
    assert [name for name, _ in reads.calls if name in EQUITY] == list(EQUITY)
    brief = state["analysis"].briefs[0]
    assert brief.symbol == "TSLA" and brief.name == "Tesla, Inc."
    assert brief.what_it_is.startswith("Electric vehicles")
    assert not brief.identity_checked
    assert not state["analysis"].candidates
    assert all(a.tool_name != "watchlist_add" for a in state["analysis"].actions)


async def test_tight_budget_fetches_market_reads_before_news(settings: Settings):
    from fakes import research_findings

    settings.max_tool_calls = 7
    reads = tesla_reads(listing=None, news=True)
    model = FakeChatModel(
        [
            plan(TESLA_STEP, ISSUER, topics=["risk"], company_query="tesla"),
            draft(TESLA_PROSE, findings=research_findings(["yahoo:TSLA"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": TESLA_GOAL, "read_limit": 7}, CONFIG)
    names = [name for name, _ in reads.calls]
    assert names[:2] == ["watchlist_list", "equity_search"]
    assert [name for name in names if name in EQUITY] == list(EQUITY)
    assert names.index("equity_quote") < names.index("equity_snapshot")
    assert not any(args.get("news") for name, args in reads.calls if name == "search_web")
    assert names[-1] == "equity_snapshot"
    assert state["reads_used"] == 7
    assert state["analysis"].briefs[0].name == "Tesla, Inc."


TESLA_GUESSED_STEPS = (
    {"id": "es1", "objective": "search equity for tesla", "tool_names": ["equity_search"]},
    {
        "id": "ep1",
        "asset": "TSLA",
        "objective": "profile tesla equity",
        "tool_names": ["equity_profile", "equity_quote", "equity_snapshot"],
    },
    {"id": "esnap1", "objective": "snapshot tesla equity", "tool_names": ["equity_snapshot"]},
    {"id": "sw1", "objective": "web search risks catalysts tesla", "tool_names": ["search_web"]},
)


async def test_tesla_company_plan_drops_guessed_ticker_and_extra_snapshot(settings: Settings):
    update = await planner(
        cast(State, {"goal": TESLA_GOAL}),
        FakeChatModel([plan(*TESLA_GUESSED_STEPS, topics=["risk"], company_query="tesla")]),
        list(READ_TOOLS),
    )
    plan_ = update["plan"]
    assert "error" not in update
    assert not any(step.asset for step in plan_.steps)
    assert not any(step.id == "esnap1" for step in plan_.steps)
    assert {"equity_search", "search_web"} <= {n for step in plan_.steps for n in step.tool_names}


async def test_tesla_failed_listing_omits_false_and_duplicate_limitations(settings: Settings):
    from fakes import research_findings

    reads = tesla_reads(listing=None)
    model = FakeChatModel(
        [
            plan(*TESLA_GUESSED_STEPS, topics=["risk"], company_query="tesla"),
            draft(TESLA_PROSE, findings=research_findings(["yahoo:TSLA"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    state = await graph.ainvoke({"goal": TESLA_GOAL}, CONFIG)
    brief = state["analysis"].briefs[0]
    limitations = state["analysis"].limitations
    assert brief.symbol == "TSLA" and brief.name == "Tesla, Inc."
    assert not brief.identity_checked
    assert [name for name, _ in reads.calls if name in EQUITY] == list(EQUITY)
    assert "The requested identity could not be cross-checked against web sources." in limitations
    assert "The listing or background web search could not be checked." in limitations
    assert not any("planned market checks" in text for text in limitations)
    assert not any("planned research checks failed" in text for text in limitations)
    assert not any("Recent events may be missing" in text for text in limitations)
    assert not any(n.step_id == "esnap1" for n in state["notes"])


async def test_tesla_news_failure_mentions_recent_events(settings: Settings):
    from fakes import research_findings

    settings.max_research_rounds = 1
    listing = {
        "results": [
            dict(
                url="https://example.org/listing",
                title="Tesla, Inc. (TSLA) Nasdaq",
                snippet="Tesla, Inc. NASDAQ: TSLA",
            )
        ]
    }
    reads = tesla_reads(listing=listing, news=False)
    reads.responses["search_web"].extend([FAILED, FAILED])
    model = FakeChatModel(
        [
            plan(TESLA_STEP, ISSUER, topics=["risk"], company_query="tesla"),
            draft(TESLA_PROSE, findings=research_findings(["yahoo:TSLA"])),
        ]
    )
    graph = build_graph(
        [reads.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
    )
    limitations = (await graph.ainvoke({"goal": TESLA_GOAL}, CONFIG))["analysis"].limitations
    assert "Recent news could not be checked. Recent events may be missing." in limitations
    assert "The listing or background web search could not be checked." not in limitations
