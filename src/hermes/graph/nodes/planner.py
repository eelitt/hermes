from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from hermes.graph import prompts
from hermes.graph.routing import CRYPTO, EQUITY
from hermes.graph.state import Analysis, Plan, ProposedAction, State
from hermes.llm import PlanError, structured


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


async def planner(state: State, model: Any, reads: list[str], run_id: str) -> dict:
    def check(plan: Plan) -> None:
        if not plan.in_scope:
            return
        ids = {step.id for step in plan.steps}
        if len(ids) != len(plan.steps) or "unplanned" in ids:
            raise PlanError("step_ids", "Use unique step IDs other than unplanned")
        if sum("watchlist_list" in step.tool_names for step in plan.steps) != 1:
            raise PlanError("watchlist_step", "Include one watchlist_list step")
        for step in plan.steps:
            step.status = "pending"
            names = set(step.tool_names)
            if names.difference(reads):
                raise PlanError("tool_allowlist", "Plan contains a tool outside the read allowlist")
            if step.asset:
                required = EQUITY if names.intersection(EQUITY) else CRYPTO
                if not names.issuperset(required):
                    raise PlanError("asset_tools", f"Named asset requires {required}")
                if required == EQUITY:
                    step.asset = step.asset.upper()

    try:
        plan = await structured(
            model,
            Plan,
            [SystemMessage(content=prompts.planner(reads)), HumanMessage(content=state["goal"])],
            check,
        )
    except ValueError as exc:
        return {"error": str(exc)}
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
            actions=[export_action(run_id, 0)],
        )
    return update
