from typing import cast

import pytest
from fakes import FakeChatModel, reply
from graph_helpers import (
    ISSUER,
    RESEARCH,
    TESLA_GOAL,
    TESLA_GUESSED_STEPS,
    WATCH,
    plan,
)

from hermes.config import Settings
from hermes.graph.nodes.planner import planner
from hermes.graph.state import State
from hermes.mcp_runtime import READ_TOOLS

pytestmark = pytest.mark.asyncio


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
