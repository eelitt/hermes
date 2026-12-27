import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ConfigDict, Field, model_validator

from hermes.graph import prompts
from hermes.graph.routing import CRYPTO, EQUITY
from hermes.graph.state import Analysis, Intent, Plan, PlanStep, ProposedAction, State
from hermes.llm import PlanError, structured
from hermes.mcp_runtime import UPSTREAM_READS
from hermes.tracing import intent_corrected

_FILLER = {
    "a",
    "about",
    "an",
    "analysis",
    "analyze",
    "analyse",
    "and",
    "as",
    "background",
    "catalyst",
    "catalysts",
    "compare",
    "comparison",
    "diligence",
    "due",
    "earnings",
    "equity",
    "for",
    "fundamentals",
    "investment",
    "listing",
    "monitor",
    "my",
    "news",
    "of",
    "or",
    "outlook",
    "password",
    "please",
    "portfolio",
    "price",
    "quote",
    "recent",
    "research",
    "risk",
    "risks",
    "secret",
    "share",
    "shares",
    "stock",
    "stocks",
    "the",
    "thesis",
    "ticker",
    "to",
    "valuation",
    "valuations",
    "watchlist",
    "with",
}
_QUERY = re.compile(r"[\w .&'()+,-]{1,160}")
_BANNED = re.compile(r"\b(my|portfolio|watchlist|password|secret|api key|research|please)\b", re.I)
_PRIVATE = re.compile(r"\b(my|portfolio|watchlist|password|secret|api key)\b", re.I)
_REQUEST = re.compile(r"\b(research|please)\b", re.I)
_GENERIC = {"stock", "shares", "equity", "ticker", "company", "listing"}


def _public_query(text: str) -> bool:
    return bool(
        _QUERY.fullmatch(text)
        and any(c.isalnum() for c in text)
        and not _BANNED.search(text)
        and text.casefold() not in _GENERIC
    )


def _in_goal(goal: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(text)}(?!\w)", goal, re.I))


def public_subject(goal: str) -> str | None:
    kept = [
        word
        for word in re.findall(r"[A-Za-z0-9]+(?:[.&'+-][A-Za-z0-9]+)*", goal)
        if word.casefold() not in _FILLER
    ]
    if not kept:
        return None
    joined = " ".join(kept)
    if _public_query(joined) and _in_goal(goal, joined):
        return joined[:100]
    for word in kept:
        if _public_query(word) and _in_goal(goal, word):
            return word[:100]
    return None


def repair_query(goal: str, query: str | None) -> str | None:
    if not query:
        return query
    text = query.strip()
    subject = public_subject(goal)
    if _PRIVATE.search(text) or not subject:
        return text
    if _REQUEST.search(text):
        return subject
    if not _in_goal(goal, text) and subject.casefold() in text.casefold():
        return subject
    return text


class PlannerOutput(Plan):
    """Require the field from the provider without changing saved Plan records."""

    model_config = ConfigDict(title="Plan")
    intent: Intent | None = Field(
        description="Required for in-scope goals. Null only for refusals."
    )

    @model_validator(mode="before")
    @classmethod
    def handle_omission(cls, value: Any) -> Any:
        # Some providers omit required fields. Only the goal-aware checker can repair this.
        if isinstance(value, dict) and "intent" not in value:
            return {**value, "intent": None}
        return value


def export_action(run_id: str, index: int, title: str | None = None) -> ProposedAction:
    action_id = f"{run_id}:{index}"
    if not title or not title.strip() or len(title.splitlines(keepends=True)) != 1:
        title = "Hermes research"
    return ProposedAction(
        action_id=action_id,
        tool_name="export_markdown",
        reason="Export the research report",
        arguments={"title": title.strip(), "source_run_id": run_id, "action_id": action_id},
    )


async def planner(state: State, model: Any, reads: list[str]) -> dict:
    def check(plan: Plan) -> None:
        if not plan.in_scope:
            return
        # The researcher always reads the watchlist first, independently of save intent.
        watch = "watchlist_list"
        watch_steps = [step for step in plan.steps if watch in step.tool_names]
        if not watch_steps:
            if len(plan.steps) >= 5:
                raise PlanError("watchlist_step", "Include one watchlist_list step")
            ids = {step.id for step in plan.steps}
            key = "watchlist"
            while key in ids:
                key += "-list"
            plan.steps.insert(
                0, PlanStep(id=key, objective="Check existing watches", tool_names=[watch])
            )
        for step in watch_steps[1:]:
            step.tool_names = [name for name in step.tool_names if name != watch]
            if not step.tool_names and step.asset is None:
                plan.steps.remove(step)
        goal = state["goal"]
        tickers = set(re.findall(r"\b[A-Z][A-Z0-9.-]*\b", goal))
        parenthesized = {
            s.upper() for s in re.findall(r"\(\s*([a-zA-Z][a-zA-Z0-9.-]{0,9})\s*\)", goal)
        }
        tickers.update(parenthesized)
        substantive = re.search(
            r"\b(research|analy[sz]e|analysis|compare|valuations?|catalysts?|background|"
            r"outlook|fundamentals|earnings|recent news|investment thesis|due diligence)\b",
            goal,
            re.I,
        )
        names_used = {n for s in plan.steps for n in s.tool_names}
        if substantive and plan.intent != "research":
            intent_corrected(missing=plan.intent is None)
            plan.intent = "research"
        if not plan.intent:
            if any(step.asset for step in plan.steps):
                plan.intent = "research" if plan.topics or plan.news_query else "price"
            elif names_used.intersection({"crypto_search", "equity_search", *UPSTREAM_READS}) or (
                names_used <= {"watchlist_list"} and "watchlist" in goal.lower()
            ):
                plan.intent = "discovery"
            elif plan.company_query or plan.news_query or plan.topics:
                plan.intent = "research"
            else:
                raise PlanError("missing_intent", "Specify research, price or discovery")
        if plan.intent == "price":
            plan.topics = []
            plan.news_query = None
            if not plan.company_query and not any(s.asset for s in plan.steps):
                plan.company_query = public_subject(goal)
            if not (plan.company_query or any(s.asset for s in plan.steps)):
                raise PlanError(
                    "incorrect_intent",
                    "Price requires a named market lookup and no research topics",
                )
        for step in plan.steps:
            if not step.asset:
                continue
            names = set(step.tool_names)
            equity = bool(names.intersection(EQUITY)) or (
                not names.intersection(CRYPTO)
                and (step.asset != step.asset.lower() or step.asset.upper() in tickers)
            )
            if equity:
                step.asset = step.asset.upper()
            required = EQUITY if equity else CRYPTO
            step.tool_names = list(dict.fromkeys([*step.tool_names, *required]))
        names_used = {n for s in plan.steps for n in s.tool_names}
        if len(parenthesized) == 1 and (plan.company_query or "equity_search" in names_used):
            ticker = next(iter(parenthesized))
            query = plan.company_query or plan.news_query or ticker
            plan.company_query = (
                re.sub(rf"\s*\(\s*{re.escape(ticker)}\s*\)$", "", query, flags=re.I).strip()
                or ticker
            )
        if plan.intent == "research" or plan.topics:
            crypto = "crypto_search" in names_used or any(
                set(CRYPTO).intersection(step.tool_names)
                or (step.asset and step.asset == step.asset.lower())
                for step in plan.steps
            )
            named = any(step.asset for step in plan.steps)
            query_ok = bool(
                plan.news_query
                and any(word.casefold() in goal.casefold() for word in plan.news_query.split())
            )
            if not named and not plan.company_query and not query_ok:
                if subject := public_subject(goal):
                    plan.news_query = subject
                    if not crypto:
                        plan.company_query = subject
        plan.news_query = repair_query(goal, plan.news_query)
        plan.company_query = repair_query(goal, plan.company_query)
        for query in (plan.news_query, plan.company_query):
            if query is not None and (
                not re.fullmatch(r"[\w .&'()+,-]{1,160}", query)
                or not any(c.isalnum() for c in query)
                or re.search(
                    r"\b(my|portfolio|watchlist|password|secret|api key|research|please)\b",
                    query,
                    re.I,
                )
            ):
                raise PlanError("query", "Use only public names and symbols")
        if plan.intent == "research" or plan.topics or plan.news_query:
            plan.topics = list(
                dict.fromkeys(["context", *plan.topics, "catalyst", "risk", "monitor", "news"])
            )
            identifiers = " ".join(s.asset for s in plan.steps if s.asset)
            plan.news_query = (
                (plan.news_query or "").strip() or plan.company_query or identifiers
            )[:500] or None
            if not plan.news_query:
                raise PlanError("news_query", "Supply a public company or project search query")
        if plan.intent == "research":
            if "compar" in goal.lower() and "comparison" not in plan.topics:
                plan.topics.append("comparison")
            if "valuat" in goal.lower() and "valuation" not in plan.topics:
                plan.topics.append("valuation")
        if (
            plan.intent == "discovery"
            and not names_used.intersection({"crypto_search", "equity_search", *UPSTREAM_READS})
            and not (names_used == {"watchlist_list"} and "watchlist" in goal.lower())
        ):
            raise PlanError("discovery", "Include a discovery tool")
        uncertain = (
            plan.verify_identity
            or "equity_search" in names_used
            or any(
                set(EQUITY).intersection(s.tool_names)
                and (not s.asset or (substantive and s.asset.upper() not in tickers))
                for s in plan.steps
            )
            or bool(
                re.search(r"\b(stock|shares?|equity|listing|ticker)\b", goal, re.I)
                and not any(s.asset and s.asset.upper() in tickers for s in plan.steps)
            )
        )
        if uncertain or plan.company_query:
            query = plan.company_query or plan.news_query
            if (
                not query
                or not re.search(r"[\w]", query)
                or not re.search(rf"(?<!\w){re.escape(query.strip())}(?!\w)", goal, re.I)
                or query.strip().casefold()
                in {"stock", "shares", "equity", "ticker", "company", "listing"}
            ):
                raise PlanError(
                    "company_query", "Provide the public issuer name or ticker from the request"
                )
            if "equity_search" not in reads or "search_web" not in reads:
                raise PlanError(
                    "identity", "Company research requires equity_search and search_web"
                )
            plan.company_query = re.sub(
                r"\s+(?:stock|shares|ticker)$", "", query.strip(), flags=re.I
            )
            plan.verify_identity = True
            plan.news_query = plan.company_query
            for name in ("equity_search", "search_web"):
                if name not in names_used:
                    if len(plan.steps) >= 5:
                        raise PlanError(
                            "identity", "Reserve steps for equity_search and search_web"
                        )
                    plan.steps.append(
                        PlanStep(id=name, objective="Verify issuer and listing", tool_names=[name])
                    )
        if plan.company_query:
            for step in plan.steps:
                if step.asset and step.asset.upper() not in tickers:
                    step.asset = None
            equity_only = [
                step
                for step in plan.steps
                if step.tool_names and set(step.tool_names) <= set(EQUITY)
            ]
            for step in equity_only[1:]:
                plan.steps.remove(step)
        if (
            plan.intent == "research"
            and not any(s.asset for s in plan.steps)
            and not plan.company_query
            and not names_used.intersection({"crypto_search", *UPSTREAM_READS})
        ):
            if not plan.news_query or not any(
                word.casefold() in goal.casefold() for word in plan.news_query.split()
            ):
                raise PlanError("news_query", "Identify a public subject from the request")
        ids = {step.id for step in plan.steps}
        if len(ids) != len(plan.steps) or ids.intersection(
            {"unplanned", "recent-news", "background", "events", "primary"}
        ):
            raise PlanError("step_ids", "Use unique, non-reserved step IDs")
        for step in plan.steps:
            step.status = "pending"
            names = set(step.tool_names)
            if names.difference(reads):
                raise PlanError("tool_allowlist", "Plan contains a tool outside the read allowlist")
            if step.asset and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,79}", step.asset):
                raise PlanError("asset", "Supply a public ticker or project ID")

    try:
        output = await structured(
            model,
            PlannerOutput,
            [SystemMessage(content=prompts.planner(reads)), HumanMessage(content=state["goal"])],
            check,
        )
    except ValueError as exc:
        return {"error": str(exc)}
    plan = Plan.model_validate(output.model_dump())
    update: dict = {
        "plan": plan,
        "reads_used": 0,
        "research_turns_used": 0,
        "research_rounds": 0,
        "actor_step": "prepare",
        "action_index": 0,
    }
    if not plan.in_scope:
        plan.save_requested = plan.note_requested = False
        plan.steps = []
        update["analysis"] = Analysis(
            summary=plan.refusal_reason or "Hermes only researches crypto and public equities.",
            briefs=[],
            candidates=[],
            gaps=plan.exclusions,
            needs_more_research=False,
            actions=[],
        )
    return update
