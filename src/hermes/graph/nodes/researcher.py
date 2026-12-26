import asyncio
import hashlib
import json
from copy import deepcopy
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, ToolException
from langchain_core.utils.function_calling import convert_to_openai_tool

from hermes.config import Settings
from hermes.graph import prompts
from hermes.graph.nodes.evidence import gap, identities, membership, project
from hermes.graph.routing import (
    CRYPTO,
    EQUITY,
    MAX_TURNS,
    Key,
    attempts,
    keys,
    outstanding,
    research_complete,
)
from hermes.graph.state import Plan, ResearchNote, State
from hermes.llm import record_usage
from hermes.mcp_runtime import UPSTREAM_READS
from hermes.tracing import llm_call, tool_call


def _schema(tool: BaseTool) -> dict:
    schema = deepcopy(convert_to_openai_tool(tool))
    params = schema["function"]["parameters"]
    params.setdefault("properties", {})["step_id"] = {
        "type": "string",
        "description": "Plan step for routing",
    }
    return schema


def _key(plan: Plan, name: str, args: dict, notes: list[ResearchNote]) -> Key:
    hint = args.pop("step_id", None)
    asset = None
    if name in CRYPTO:
        asset = args.get("coin_id")
    elif name in EQUITY:
        asset = str(args.get("symbol", "")).upper()
    candidates = [s for s in plan.steps if name in s.tool_names and (hint is None or s.id == hint)]
    matches = [s for s in candidates if (s.id, name, asset) in keys(s)]
    if (
        not matches
        and name in CRYPTO
        and asset
        and any(n.tool == "crypto_search" and n.metadata.get("coin_id") == asset for n in notes)
    ):
        matches = [s for s in candidates if s.asset is None]
        if len(matches) == 1:
            matches[0].asset = asset
    return (matches[0].id if len(matches) == 1 else "unplanned", name, asset)


async def _invoke(tool: BaseTool, args: dict, timeout: float) -> dict:
    try:
        async with asyncio.timeout(timeout):
            result = await tool.ainvoke(
                {"type": "tool_call", "name": tool.name, "id": "read", "args": args}
            )
        if isinstance(result, ToolMessage):
            if result.status == "error":
                return {"ok": False}
            if tool.name in UPSTREAM_READS:
                # Third-party MCP results do not use the owned servers' envelope.
                text = result.text
                if not text and isinstance(result.artifact, dict):
                    text = json.dumps(result.artifact.get("structured_content"))
                return {"ok": True, "data": {"text": text[:1200]}}
            if isinstance(result.artifact, dict) and "structured_content" in result.artifact:
                return result.artifact["structured_content"]
            if isinstance(result.content, str):
                return json.loads(result.content)
        return result if isinstance(result, dict) else {"ok": False}
    except TimeoutError:
        return {"ok": False, "error": {"code": "timeout"}}
    except (ToolException, ValueError, OSError, RuntimeError):
        return {"ok": False, "error": {"code": "upstream"}}


async def researcher(
    state: State, model: Any, reads: dict[str, BaseTool], settings: Settings
) -> dict:
    assert state["plan"] is not None
    plan = state["plan"].model_copy(deep=True)
    previous = state.get("notes", [])
    notes = previous.copy()
    used, turns = state["reads_used"], state["research_turns_used"]
    limit = settings.max_tool_calls
    successful = {
        n.metadata["request_id"] for n in notes if n.code == "ok" and "request_id" in n.metadata
    }

    async def dispatch(key: Key, args: dict, model_id: str | None = None) -> None:
        nonlocal used
        # Search terms and exact membership keys matter even when the plan key is identical.
        normalized = args
        if key[1] in EQUITY:
            normalized = {**args, "symbol": key[2]}
        elif key[1] == "watchlist_list":
            normalized = {"limit": 20, "keys": None, **args}
        request = json.dumps([key, normalized], sort_keys=True)
        request_id = hashlib.sha256(request.encode()).hexdigest()
        if request_id in successful:
            return
        used += 1
        with tool_call(
            key[1], step_id=key[0], model_id=model_id, research_round=state["research_rounds"] + 1
        ) as call:
            result = await _invoke(reads[key[1]], args, settings.tool_timeout_seconds)
            projected = project(key, args, result)
            ok = projected[0].code == "ok"
            code = None if ok else projected[0].code
            call.update(ok=ok, error_code=code, payload=result.get("data" if ok else "error"))
        if projected[0].code == "ok":
            successful.add(request_id)
            projected[0].metadata["request_id"] = request_id
        notes.extend(projected)

    watch_step = next(
        (s.id for s in plan.steps if "watchlist_list" in s.tool_names),
        plan.steps[0].id if plan.steps else "watchlist",
    )
    watch = (watch_step, "watchlist_list", None)
    if used < limit and not any(
        n.source.startswith("watchlist:") or "tool=watchlist_list " in n.claim for n in notes
    ):
        await dispatch(watch, {})

    bound = model.bind_tools([_schema(tool) for tool in reads.values()])
    while used < limit and turns < MAX_TURNS:
        if research_complete(plan, notes):
            break
        context = {
            "plan": plan.model_dump(),
            "outstanding": outstanding(plan, notes),
            "receipts": [n.metadata["receipt"] for n in notes if "receipt" in n.metadata],
            "reads_left": limit - used,
            "turns_left": MAX_TURNS - turns,
        }
        turns += 1
        try:
            with llm_call() as call_info:
                async with asyncio.timeout(settings.model_timeout_seconds):
                    response = await bound.ainvoke(
                        [
                            SystemMessage(content=prompts.researcher(settings)),
                            HumanMessage(content=state["goal"]),
                            HumanMessage(content=json.dumps(context)),
                        ]
                    )
                record_usage(call_info, response)
        except TimeoutError:
            notes.append(gap(("researcher", "model", None), "timeout"))
            continue
        if not response.tool_calls:
            break
        before = used
        for call in response.tool_calls:
            if used >= limit:
                break
            name, args = call["name"], dict(call["args"])
            if name not in reads:
                notes.append(gap(("unplanned", name, None), "disallowed"))
                continue
            if name in CRYPTO + EQUITY:
                field = "coin_id" if name in CRYPTO else "symbol"
                if not isinstance(args.get(field), str) or not args[field]:
                    notes.append(gap(("unplanned", name, None), "invalid_input"))
                    continue
            key = _key(plan, name, args, notes)
            if (
                plan.news_query
                and used == limit - 1
                and (key[0] == "unplanned" or key in attempts(notes))
                and not any(n.step_id == "recent-news" for n in notes)
            ):
                continue
            await dispatch(key, args, call_info.get("span_id"))
        if used == before:
            break

    missing = []
    for item in identities(notes).values():
        if not item.get("symbol"):
            continue
        key_data = {"asset_type": item["asset_type"], "symbol": item["symbol"]}
        if key_data not in missing and not membership(notes, item["asset_type"], item["symbol"])[0]:
            missing.append(key_data)
    if missing and used < limit:
        await dispatch(watch, {"keys": missing})

    if plan.news_query and "search_web" in reads:
        news = ("recent-news", "search_web", None)
        need_news = attempts(notes).get(news) != "ok"
        subjects = [
            (step.asset, "crypto_profile" in step.tool_names) for step in plan.steps if step.asset
        ]
        if not subjects:
            subjects = [(None, any("crypto_profile" in s.tool_names for s in plan.steps))]
        for asset, crypto in subjects:
            if used >= limit - int(need_news):
                break
            key = ("background", "search_web", asset)
            if key in attempts(notes) or any(
                n.requested_asset == asset
                and n.metadata.get("field") in ("description", "summary")
                and n.claim.strip()
                for n in notes
            ):
                continue
            focus = (
                "official project network token utility"
                if crypto
                else "company products services revenue business overview"
            )
            query = asset if asset and len(subjects) > 1 else plan.news_query
            await dispatch(key, {"query": f"{query[:420]} {focus}"})
        if need_news and used < limit:
            await dispatch(news, {"query": plan.news_query, "news": True})
        if state.get("deep"):
            for step_id, focus in [
                ("primary", "official filings investor relations or project documentation"),
                ("events", "upcoming announced dates earnings launches or network upgrades"),
            ]:
                key = (step_id, "search_web", None)
                if used < limit and key not in attempts(notes):
                    await dispatch(key, {"query": f"{plan.news_query[:420]} {focus}"})

    latest = attempts(notes)
    for step in plan.steps:
        planned = keys(step)
        absent = [key for key in planned if key not in latest]
        for key in absent:
            if not any(
                (n.step_id, n.tool, n.requested_asset) == key and n.code == "not_called"
                for n in notes
            ):
                notes.append(gap(key, "not_called"))
        done = (
            not absent
            if planned
            else any(
                n.step_id == step.id and n.kind == "fact" and "receipt" not in n.metadata
                for n in notes
            )
        )
        step.status = "done" if done else "skipped"
    if used >= limit:
        notes.append(gap(("researcher", "reads", None), "budget_exhausted"))
    if turns >= MAX_TURNS:
        notes.append(gap(("researcher", "turns", None), "budget_exhausted"))
    return {
        "plan": plan,
        "notes": notes[len(previous) :],
        "research_rounds": state["research_rounds"] + 1,
        "reads_used": used,
        "research_turns_used": turns,
    }
