import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fakes import FakeChatModel, batch, reply
from graph_helpers import (
    CONFIG,
    FAILED,
    ISSUER,
    NOTE,
    PROSE,
    RESEARCH,
    STOCK,
    TESLA_GOAL,
    TESLA_GUESSED_STEPS,
    TESLA_PROSE,
    TESLA_STEP,
    UNSUPPORTED,
    UPSTREAM,
    WATCH,
    Reads,
    draft,
    plan,
    tesla_reads,
)

from hermes.config import Settings
from hermes.graph.builder import build_graph
from hermes.graph.render import render_export
from hermes.graph.routing import EQUITY, attempts
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS

pytestmark = pytest.mark.asyncio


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
