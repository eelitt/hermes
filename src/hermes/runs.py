"""Single-thread run orchestration, durable approvals and crash reconciliation."""

import asyncio
import json
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic_core import to_jsonable_python

from hermes.config import Settings, load_settings
from hermes.domain import db
from hermes.graph import state
from hermes.graph.builder import build_graph
from hermes.graph.nodes.actor import UncertainWrite
from hermes.llm import get_chat_model
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS, open_tools
from hermes.tracing import Trace


class HermesError(Exception):
    """Expected failure safe to display at the command line."""


def validate_thread(thread_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", thread_id) or Path(thread_id).is_reserved():
        raise HermesError("Thread ID must be 1..80 letters, digits, underscores or hyphens")


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) can terminate a process on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such PID
        try:
            return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) != 0
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def _exclusive(root: Path, thread_id: str) -> Iterator[None]:
    lock = root / "serve.lock"
    if lock.exists():
        try:
            info = json.loads(lock.read_text(encoding="utf-8"))
            if _alive(int(info["pid"])):
                raise HermesError(f"Hermes is serving at {info['host']}:{info['port']}")
        except (KeyError, ValueError, TypeError) as exc:
            raise HermesError("Cannot verify serve.lock") from exc
        lock.unlink(missing_ok=True)
    folder = root / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{thread_id}.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise HermesError(f"Thread {thread_id} is already running") from exc
        yield


def _start(root: Path, thread_id: str, goal: str | None) -> str:
    db.initialize(root)
    with db.connect(root) as conn:
        if goal is None:
            row = conn.execute("SELECT status, goal FROM runs WHERE id=?", (thread_id,)).fetchone()
            if not row:
                raise HermesError(f"Unknown thread: {thread_id}")
            if row["status"] not in ("running", "interrupted"):
                raise HermesError(f"Thread is already {row['status']}")
            return row["goal"]
        else:
            if (root / "runs" / f"{thread_id}.json").exists():
                raise HermesError(f"Thread already exists: {thread_id}")
            try:
                conn.execute(
                    "INSERT INTO runs (id, goal, status, created_at) VALUES (?, ?, 'running', ?)",
                    (thread_id, goal, datetime.now(UTC).isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise HermesError(f"Thread already exists: {thread_id}") from exc
            return goal


def _update_row(root: Path, data: dict) -> None:
    with db.connect(root) as conn:
        conn.execute(
            """UPDATE runs SET status=?, artifact_path=?, prompt_tokens=?, completion_tokens=?,
               finished_at=? WHERE id=?""",
            (
                data["status"],
                data.get("artifact_path"),
                data["usage"]["prompt_tokens"],
                data["usage"]["completion_tokens"],
                data.get("finished_at"),
                data["id"],
            ),
        )


def _snapshot(trace: Trace, values: dict) -> None:
    for key in (
        "plan",
        "notes",
        "analysis",
        "actions",
        "artifact_path",
        "actor_step",
        "action_index",
        "research_rounds",
        "reads_used",
        "research_turns_used",
        "auto_approve",
    ):
        if key in values:
            trace.data[key] = to_jsonable_python(values[key])


def _reconcile(trace: Trace, snapshot: Any) -> dict | None:
    data = trace.data
    _snapshot(trace, snapshot.values)
    pending = snapshot.interrupts[0].value if snapshot.interrupts else None
    error = snapshot.values.get("error")
    if not snapshot.created_at:
        error = "Missing checkpoint"
    if error:
        status = "failed"
    elif pending:
        status = "interrupted"
    elif snapshot.next:
        status = "running"
    else:
        status = "completed"
    data.update(
        status=status,
        error=error,
        pending=pending,
        artifact_path=snapshot.values.get("artifact_path"),
        finished_at=None,
    )
    if status in ("completed", "failed"):
        data["finished_at"] = snapshot.created_at or datetime.now(UTC).isoformat()
    return pending


def _decision(pending: dict, decision: dict) -> None:
    if (
        decision.get("action_id") != pending["action_id"]
        or type(decision.get("approved")) is not bool
    ):
        raise HermesError("Decision does not match the pending action")
    if "tool_name" in decision and decision["tool_name"] != pending["tool_name"]:
        raise HermesError("Decision does not match the pending tool")


async def run(
    settings: Settings,
    thread_id: str,
    *,
    goal: str | None = None,
    yes: bool = False,
    decision: dict | None = None,
    ask: Callable[[dict], bool] | None = None,
    model: Any = None,
    tools: list[BaseTool] | None = None,
) -> dict:
    """Start with a goal, or resume from disk. Without a decision source, return at approval."""
    validate_thread(thread_id)
    load_settings()
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.types import Command

    root = settings.data_dir
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}, "recursion_limit": 64}
    started = perf_counter()
    with _exclusive(root, thread_id):
        if goal is not None and decision is not None:
            raise HermesError("A new run has no pending approval")
        if goal is not None and model is None:
            if not settings.xai_api_key or not settings.llm_model:
                raise HermesError("Missing XAI_API_KEY or HERMES_LLM_MODEL")
            model = get_chat_model(settings)
        saved_goal = _start(root, thread_id, goal)
        async with AsyncExitStack() as stack:
            saver = await stack.enter_async_context(
                AsyncSqliteSaver.from_conn_string(str(root / "checkpoints.db"))
            )
            saver.serde = JsonPlusSerializer(
                allowed_msgpack_modules=(
                    state.Plan,
                    state.PlanStep,
                    state.ResearchNote,
                    state.SnapshotFact,
                    state.AssetBrief,
                    state.WatchCandidate,
                    state.ProposedAction,
                    state.Analysis,
                    state.ActionRecord,
                )
            )
            pending = None
            command: Any = None
            if goal is None:
                try:
                    trace = Trace.restore(settings, thread_id)
                except FileNotFoundError:
                    # A process may have died between inserting the row and its first checkpoint.
                    trace = Trace(settings, thread_id, saved_goal, sorted(READ_TOOLS))
                inspector = build_graph([], saver, settings=settings)
                snapshot = await inspector.aget_state(config)
                pending = _reconcile(trace, snapshot)
                trace.save()
                _update_row(root, trace.data)
                if trace.data["status"] in ("failed", "completed"):
                    return trace.data
                if decision is not None:
                    if pending is None:
                        raise HermesError("No approval pending")
                    _decision(pending, decision)
                if pending and not (decision or yes or ask):
                    return trace.data
            else:
                command = {"goal": goal, "auto_approve": yes or settings.auto_approve}

            gaps = []
            if tools is None:
                try:
                    tools, gaps = await stack.enter_async_context(open_tools(settings))
                except Exception as exc:
                    if goal is not None:
                        trace = Trace(settings, thread_id, goal, sorted(READ_TOOLS))
                        trace.data.update(
                            status="failed",
                            error="MCP startup failed",
                            finished_at=datetime.now(UTC).isoformat(),
                        )
                        trace.save()
                        _update_row(root, trace.data)
                    raise HermesError(
                        f"MCP startup failed for {thread_id}: {type(exc).__name__}"
                    ) from exc
            if goal is not None:
                trace = Trace(
                    settings, thread_id, goal, [t.name for t in tools if t.name not in WRITE_TOOLS]
                )
                trace.event("run.started", goal=goal, **trace.data["llm"])
            if gaps:
                trace.data.setdefault("server_gaps", []).extend(gaps)
            graph = build_graph(tools, saver, model=model, settings=settings)
            data = trace.data
            with trace.activate():
                while True:
                    if pending:
                        if decision is not None:
                            approved = decision["approved"]
                            decision = None
                        elif yes:
                            approved = True
                        elif ask:
                            approved = ask(pending)
                        else:
                            break
                        answer = {"action_id": pending["action_id"], "approved": approved}
                        _decision(pending, answer)
                        trace.event("approval.resumed", tool_name=pending["tool_name"], **answer)
                        command = Command(resume={**answer, "auto_approve": yes})
                    data.update(status="running", pending=None, error=None)
                    trace.save()
                    _update_row(root, data)
                    try:
                        async for checkpoint in graph.astream(
                            command, config, stream_mode="checkpoints", durability="sync"
                        ):
                            _snapshot(trace, checkpoint["values"])
                            trace.save()
                    except UncertainWrite as exc:
                        data["error"] = f"Uncertain write {exc}; resume this thread to retry"
                        break
                    except asyncio.CancelledError:
                        data.update(
                            status="cancelled",
                            error="cancelled",
                            finished_at=datetime.now(UTC).isoformat(),
                        )
                        trace.save()
                        _update_row(root, data)
                        raise
                    except Exception as exc:
                        # A saved, continuable step is not a terminal failure. Avoid printing
                        # provider exceptions, which can contain request data or credentials.
                        _reconcile(trace, await graph.aget_state(config))
                        data["error"] = f"Run stopped: {type(exc).__name__}"
                        break
                    pending = _reconcile(trace, await graph.aget_state(config))
                    if not pending:
                        break
                    trace.event(
                        "approval.waiting",
                        action_id=pending["action_id"],
                        tool_name=pending["tool_name"],
                    )
                    trace.save()
                    _update_row(root, data)
            trace.save()
            _update_row(root, data)
            trace.event(
                "run.finished",
                status=data["status"],
                latency_ms=int((perf_counter() - started) * 1000),
                estimate=data["estimate"],
                usage=data["usage"],
            )
            return data
