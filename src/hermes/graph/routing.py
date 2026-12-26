from hermes.config import Settings
from hermes.graph.state import Plan, PlanStep, ResearchNote, State

type Key = tuple[str, str, str | None]
CRYPTO = ("crypto_quote", "crypto_profile")
EQUITY = ("equity_quote", "equity_profile", "equity_snapshot")
ASSET_TOOLS = CRYPTO + EQUITY
MAX_TURNS = 8
RETRYABLE = {"rate_limited", "timeout", "upstream", "not_found"}


def keys(step: PlanStep) -> list[Key]:
    return [
        (step.id, name, step.asset if name in ASSET_TOOLS else None) for name in step.tool_names
    ]


def attempts(notes: list[ResearchNote]) -> dict[Key, str]:
    return {
        (n.step_id, n.tool, n.requested_asset): n.code for n in notes if "receipt" in n.metadata
    }


def outstanding(plan: Plan, notes: list[ResearchNote]) -> list[Key]:
    latest = attempts(notes)
    return [
        key
        for step in plan.steps
        for key in keys(step)
        if key not in latest or latest[key] in RETRYABLE
    ]


def research_complete(plan: Plan, notes: list[ResearchNote]) -> bool:
    planned = [key for step in plan.steps for key in keys(step)]
    latest = attempts(notes)
    if not planned or any(latest.get(key) != "ok" for key in planned):
        return False
    # A search-only discovery plan still needs a quote before it can save a match.
    if plan.save_requested and any(name == "crypto_search" for _, name, _ in planned):
        matches = {n.metadata.get("coin_id") for n in notes if n.tool == "crypto_search"}
        return any(
            n.tool == "crypto_quote" and n.metadata.get("coin_id") in matches
            for n in notes
            if n.metadata.get("coin_id")
        )
    return True


def news_missing(plan: Plan, notes: list[ResearchNote]) -> bool:
    key = ("recent-news", "search_web", None)
    return bool(plan.news_query and attempts(notes).get(key, "not_found") in RETRYABLE)


def can_retry(state: State, settings: Settings) -> bool:
    plan = state.get("plan")
    return bool(
        plan
        and state["research_rounds"] < settings.max_research_rounds
        and state["reads_used"] < settings.max_tool_calls
        and state["research_turns_used"] < MAX_TURNS
        and (outstanding(plan, state["notes"]) or news_missing(plan, state["notes"]))
    )


def after_planner(state: State) -> str:
    if state.get("error"):
        return "__end__"
    plan = state["plan"]
    return "researcher" if plan and plan.in_scope else "__end__"


def after_researcher(state: State) -> str:
    return "__end__" if state.get("error") else "analyst"


def after_analyst(state: State) -> str:
    if state.get("error"):
        return "__end__"
    analysis = state["analysis"]
    return "researcher" if analysis and analysis.needs_more_research else "actor"


def after_actor(state: State) -> str:
    analysis = state["analysis"]
    if state.get("error") or not analysis or state["action_index"] >= len(analysis.actions):
        return "__end__"
    return "actor"
