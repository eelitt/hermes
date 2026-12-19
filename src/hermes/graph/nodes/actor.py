from hermes.domain.models import Export, NoteSave, WatchAdd
from hermes.graph.render import render_export
from hermes.graph.state import ActionRecord, State
from hermes.mcp_runtime import WRITE_TOOLS

SCHEMAS = {"watchlist_add": WatchAdd, "note_save": NoteSave, "export_markdown": Export}


def actor(state: State) -> dict:
    """Prepare one frozen proposal. Approval and execution belong to Phase 4."""
    analysis = state["analysis"]
    assert analysis
    proposal = analysis.actions[state["action_index"]]
    record = ActionRecord(**proposal.model_dump(), status="proposed")
    args = record.arguments
    if record.tool_name == "export_markdown":
        args["body_markdown"] = render_export(
            args["title"], state["goal"], analysis, state.get("actions", [])
        )
    try:
        if record.tool_name not in WRITE_TOOLS or args.get("action_id") != record.action_id:
            raise ValueError("Invalid write proposal")
        SCHEMAS[record.tool_name].model_validate(args)
    except ValueError as exc:
        record.status, record.result = "failed", str(exc)
        return {"actions": [record], "actor_step": "advance"}
    return {"actions": [record], "actor_step": "decide"}
