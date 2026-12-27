import json
from pathlib import Path

import httpx
import pytest
from fakes import FakeChatModel, batch, reply
from fastmcp import Client
from fastmcp.client.group import ClientGroup
from graph_helpers import (
    BTC,
    COIN,
    CONFIG,
    EMPTY,
    ETH,
    FAILED,
    GOAL,
    NOTE,
    PROFILE,
    PROSE,
    QUOTE,
    STOCK,
    UPSTREAM,
    WATCH,
    Reads,
    draft,
    plan,
)
from langchain_core.messages import SystemMessage

from hermes.config import Settings
from hermes.graph.builder import build_graph
from hermes.graph.render import render_export
from hermes.graph.routing import CRYPTO, EQUITY, attempts, outstanding
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio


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
