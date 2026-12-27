from hermes.config import Settings
from hermes.graph.state import Plan, PlanStep, ResearchNote, State

type Key = tuple[str, str, str | None]
CRYPTO = ("crypto_quote", "crypto_profile")
EQUITY = ("equity_quote", "equity_profile", "equity_snapshot")
ASSET_TOOLS = CRYPTO + EQUITY
MAX_TURNS = 8
RETRYABLE = {"rate_limited", "timeout", "upstream", "not_found", "access_challenge"}


def channel(name: str, news: bool = False, provider: str = "ddgs") -> str:
    if name == "search_web":
        return provider + (".news" if news else ".text")
    if name in EQUITY:
        return "yahoo.market"
    if name == "equity_search":
        return "yahoo.search"
    if name in CRYPTO or name == "crypto_search":
        return "coingecko"
    return name


def blocked(notes: list[ResearchNote], provider: str) -> bool:
    recent = [n.code for n in notes if n.metadata.get("provider") == provider]
    return len(recent) >= 2 and recent[-1] in RETRYABLE - {"not_found"} and recent[-2] == recent[-1]


def available(
    notes: list[ResearchNote], name: str, settings: Settings, news: bool = False
) -> list[str]:
    channels = [channel(name, news)]
    if name == "search_web":
        channels.append(channel(name, news, "tavily" if settings.tavily_api_key else "yahoo"))
    return [provider for provider in channels if not blocked(notes, provider)]


def keys(step: PlanStep) -> list[Key]:
    return [
        (step.id, name, step.asset if name in ASSET_TOOLS else None) for name in step.tool_names
    ]


def attempts(notes: list[ResearchNote]) -> dict[Key, str]:
    return {
        (n.step_id, n.tool, n.requested_asset): n.code
        for n in notes
        if "receipt" in n.metadata and not n.metadata.get("provisional")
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
    done = {"ok", "identity_conflict", "empty_results"}
    if not planned or any(latest.get(key) not in done for key in planned):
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
    notes = state["notes"]

    return bool(
        plan
        and state["research_rounds"] < settings.max_research_rounds
        and state["reads_used"] < settings.max_tool_calls
        and state["research_turns_used"] < MAX_TURNS
        and (
            any(
                available(notes, name, settings)
                for _, name, _ in outstanding(plan, notes)
                if not (
                    plan.company_query
                    and name in EQUITY
                    and not any(n.source.startswith("equity_search:") for n in notes)
                )
            )
            or (news_missing(plan, notes) and available(notes, "search_web", settings, True))
        )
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
    if not analysis or analysis.research_quality == "insufficient_evidence":
        return "__end__"
    return "researcher" if analysis.needs_more_research else "actor"


def after_actor(state: State) -> str:
    analysis = state["analysis"]
    if state.get("error") or not analysis or state["action_index"] >= len(analysis.actions):
        return "__end__"
    return "actor"
