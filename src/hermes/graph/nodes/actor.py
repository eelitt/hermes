import asyncio
import json
from datetime import UTC, datetime

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from hermes.domain.models import Export, NoteSave, WatchAdd
from hermes.graph.render import render_export
from hermes.graph.state import ActionRecord, State
from hermes.mcp_runtime import WRITE_TOOLS
from hermes.tracing import tool_call

SCHEMAS = {"watchlist_add": WatchAdd, "note_save": NoteSave, "export_markdown": Export}


class UncertainWrite(Exception):
    """Stop at the durable approval; a retry must use the same receipt key."""


def _prepare(state: State, run_id: str) -> dict:
    analysis = state["analysis"]
    assert analysis
    proposal = analysis.actions[state["action_index"]]
    record = ActionRecord(**proposal.model_dump(), status="proposed")
    args = record.arguments
    try:
        if (
            record.tool_name not in WRITE_TOOLS
            or record.action_id != f"{run_id}:{state['action_index']}"
            or args.get("action_id") != record.action_id
        ):
            raise ValueError("Invalid write proposal")
        if record.tool_name == "export_markdown":
            args["body_markdown"] = render_export(
                args.get("title", ""), state["goal"], analysis, state.get("actions", [])
            )
        SCHEMAS[record.tool_name].model_validate(args)
    except ValueError as exc:
        record.status, record.result = "failed", str(exc)
        return {"actions": [record], "actor_step": "advance"}
    return {"actions": [record], "actor_step": "decide"}


def _decide(record: ActionRecord, auto: bool) -> dict:
    from langgraph.types import interrupt

    if auto:
        approved = True
    else:
        decision = interrupt(
            record.model_dump(
                include={"action_id", "tool_name", "arguments", "reason"}, mode="json"
            )
        )
        if (
            decision.get("action_id") != record.action_id
            or type(decision.get("approved")) is not bool
        ):
            raise ValueError("Decision does not match the pending action")
        approved = decision["approved"]
        auto = decision.get("auto_approve") is True and approved
    record.decision = "automatic" if auto else "manual"
    record.decided_at = datetime.now(UTC)
    record.status = "approved" if approved else "rejected"
    return {
        "actions": [record],
        "actor_step": "execute" if approved else "advance",
        "auto_approve": auto,
    }


async def _execute(record: ActionRecord, tool: BaseTool, timeout: float) -> dict:
    if record.status != "approved" or tool.name != record.tool_name:
        raise ValueError("Write has no matching approval")
    update = {"actions": [record], "actor_step": "advance"}
    with tool_call(tool.name, action_id=record.action_id) as call:
        try:
            async with asyncio.timeout(timeout):
                response = await tool.ainvoke(
                    {
                        "type": "tool_call",
                        "name": tool.name,
                        "id": record.action_id,
                        "args": record.arguments,
                    }
                )
            if isinstance(response, ToolMessage):
                if response.status == "error":
                    raise ValueError("No confirmed envelope")
                if isinstance(response.artifact, dict):
                    response = response.artifact["structured_content"]
                else:
                    response = json.loads(str(response.content))
            if response["ok"] is True:
                data = response["data"]
                record.result = json.dumps(data, ensure_ascii=False)
                if tool.name == "export_markdown":
                    update["artifact_path"] = data["path"]
                record.status = "completed"
                call.update(ok=True, error_code=None, payload=data)
            elif response["ok"] is False:
                failure = response["error"]
                record.status = "failed"
                record.result = failure["message"]
                call.update(ok=False, error_code=failure["code"], payload=failure)
            else:
                raise ValueError("No confirmed envelope")
        except Exception as exc:
            code = "timeout" if isinstance(exc, TimeoutError) else "uncertain"
            call.update(ok=False, error_code=code, payload={})
            raise UncertainWrite(record.action_id) from exc
    return update


async def actor(state: State, writes: dict[str, BaseTool], timeout: float, run_id: str) -> dict:
    phase = state["actor_step"]
    if phase == "prepare":
        return _prepare(state, run_id)
    index = state["action_index"]
    record = state["actions"][index].model_copy(deep=True)
    if phase == "decide":
        analysis = state["analysis"]
        return _decide(
            record,
            state.get("auto_approve", False)
            and bool(analysis and analysis.research_quality != "partial"),
        )
    if phase == "execute":
        return await _execute(record, writes[record.tool_name], timeout)
    return {"action_index": index + 1, "actor_step": "prepare"}
