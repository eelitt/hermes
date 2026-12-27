import pytest
from graph_helpers import COIN, EMPTY, ISSUER, PROSE, RESEARCH, STOCK, UNSUPPORTED, UPSTREAM, WATCH

from hermes.config import Settings
from hermes.graph.routing import EQUITY

pytestmark = pytest.mark.asyncio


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
