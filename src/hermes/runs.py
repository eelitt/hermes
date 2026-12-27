"""Single-thread run orchestration, durable approvals and crash reconciliation."""

import asyncio
import json
import os
import re
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass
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


class TraceBlocked(HermesError):
    """Keep the original file and durable run status intact until recovery is possible."""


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


def _check_server(root: Path) -> None:
    lock = root / "serve.lock"
    if lock.exists():
        try:
            info = json.loads(lock.read_text(encoding="utf-8"))
            if _alive(int(info["pid"])):
                raise HermesError(f"Hermes is serving at {info['host']}:{info['port']}")
        except (KeyError, ValueError, TypeError) as exc:
            raise HermesError("Cannot verify serve.lock") from exc
        lock.unlink(missing_ok=True)


@contextmanager
def _lock(path: Path, message: str, *, shared: bool = False) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import ctypes
                import msvcrt
                from ctypes import wintypes

                # The CRT's LK_NBRLCK is exclusive too. LockFileEx supports shared CLI readers.
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                file = wintypes.HANDLE(msvcrt.get_osfhandle(handle.fileno()))
                overlapped = (ctypes.c_size_t * 5)()
                flags = 1 if shared else 3  # FAIL_IMMEDIATELY, optionally EXCLUSIVE_LOCK
                if not kernel.LockFileEx(file, flags, 0, 1, 0, ctypes.byref(overlapped)):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                import fcntl

                mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                fcntl.flock(handle, mode | fcntl.LOCK_NB)
        except OSError as exc:
            raise HermesError(message) from exc
        yield


@contextmanager
def _exclusive(root: Path, thread_id: str) -> Iterator[None]:
    _check_server(root)
    with _lock(root / ".runner.lock", "Hermes server starting", shared=True):
        _check_server(root)
        with _lock(root / "runs" / f"{thread_id}.lock", f"Thread {thread_id} is already running"):
            yield


@contextmanager
def serve_lock(settings: Settings) -> Iterator[None]:
    root = settings.data_dir
    with _lock(root / ".runner.lock", "Hermes is already running"):
        _check_server(root)
        lock = root / "serve.lock"
        info = {"pid": os.getpid(), "host": settings.ui_host, "port": settings.ui_port}
        lock.write_text(json.dumps(info), encoding="utf-8")
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)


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
            reserved = conn.execute(
                "SELECT 1 FROM deleted_runs WHERE id=?", (thread_id,)
            ).fetchone()
            if reserved or (root / "runs" / f"{thread_id}.json").exists():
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
        "deep",
        "read_limit",
        "research_turns_used",
        "auto_approve",
    ):
        if key in values:
            trace.data[key] = to_jsonable_python(values[key])
    if analysis := trace.data.get("analysis"):
        for field in ("research_quality", "quality_reasons"):
            trace.data[field] = analysis.get(field)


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
        next_node=snapshot.next[0] if snapshot.next else None,
        status=status,
        error=error,
        pending=pending,
        artifact_path=snapshot.values.get("artifact_path"),
        finished_at=None,
    )
    if status in ("completed", "failed"):
        data["finished_at"] = snapshot.created_at or datetime.now(UTC).isoformat()
    trace.approvals(pending)
    return pending


def _decision(pending: dict, decision: dict) -> None:
    if (
        decision.get("action_id") != pending["action_id"]
        or type(decision.get("approved")) is not bool
    ):
        raise HermesError("Decision does not match the pending action")
    if "tool_name" in decision and decision["tool_name"] != pending["tool_name"]:
        raise HermesError("Decision does not match the pending tool")


async def _saver(stack: AsyncExitStack, root: Path) -> Any:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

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
            state.Finding,
            state.Article,
            state.WatchCandidate,
            state.ProposedAction,
            state.Analysis,
            state.ActionRecord,
        )
    )
    return saver


@dataclass
class Session:
    saver: Any
    tools: list[BaseTool]
    gaps: list[str]
    history: dict[str, dict]


def _restore(settings: Settings, row: sqlite3.Row) -> Trace:
    """Called under the runner lock. Never overwrite an unpreserved trace."""
    key = row["id"]
    blocked = False
    try:
        return Trace.restore(settings, key)
    except FileNotFoundError:
        pass
    except ValueError:
        path = settings.data_dir / "runs" / f"{key}.json"
        try:
            with path.with_suffix(f".{uuid.uuid4().hex}.corrupt").open("xb") as backup:
                backup.write(path.read_bytes())
                backup.flush()
                os.fsync(backup.fileno())
        except OSError:
            blocked = True
    except OSError:
        blocked = True
    trace = Trace(settings, key, row["goal"], [])
    trace.rebuilt = True
    usage = {k: row[k] for k in ("prompt_tokens", "completion_tokens")}
    trace.data.update(
        history_incomplete=True,
        started_at=row["created_at"],
        finished_at=row["finished_at"],
        status=row["status"],
        artifact_path=row["artifact_path"],
        usage_baseline=usage.copy(),
        usage=usage,
        llm={"provider": "grok", "model": "unknown"},
        estimate={"prompt_tokens": None},
    )
    if blocked:
        trace.data["preservation_failed"] = True
        trace.data["error"] = "Could not preserve damaged trace. Check file access before resuming."
    return trace


def _restore_row(settings: Settings, key: str) -> Trace:
    with db.connect(settings.data_dir) as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
    if row is None:
        raise HermesError("Unknown thread")
    trace = _restore(settings, row)
    trace.data["created_at"] = row["created_at"]
    if trace.data.get("preservation_failed"):
        raise TraceBlocked(trace.data["error"])
    return trace


@asynccontextmanager
async def serving(settings: Settings, tools: list[BaseTool] | None) -> AsyncIterator[Session]:
    load_settings()
    root = settings.data_dir
    with serve_lock(settings):
        db.initialize(root)
        async with AsyncExitStack() as stack:
            saver = await _saver(stack, root)
            inspector = build_graph([], saver, settings=settings)
            with db.connect(root) as conn:
                rows = conn.execute("SELECT * FROM runs ORDER BY created_at").fetchall()
                pending = conn.execute("SELECT id FROM pending_deletions").fetchall()
            for item in pending:
                await cleanup_deleted(root, saver, item["id"])
            history = {}
            for row in rows:
                key = row["id"]
                validate_thread(key)
                trace = _restore(settings, row)
                history[key] = trace.data
                trace.data["created_at"] = row["created_at"]
                if trace.data.get("preservation_failed"):
                    continue
                active = row["status"] in ("running", "interrupted")
                if active:
                    snapshot = await inspector.aget_state({"configurable": {"thread_id": key}})
                    _reconcile(trace, snapshot)
                else:
                    trace.data.update(status=row["status"], artifact_path=row["artifact_path"])
                if active or trace.rebuilt:
                    try:
                        trace.save()
                    except OSError:
                        trace.data.update(
                            preservation_failed=True, error="Unable to save recovered trace."
                        )
                        continue
                    if active:
                        _update_row(root, trace.data)
            gaps = []
            if tools is None:
                tools, gaps = await stack.enter_async_context(open_tools(settings))
            yield Session(saver, tools, gaps, history)


async def cleanup_deleted(root: Path, saver: Any, key: str) -> bool:
    validate_thread(key)
    try:
        (root / "runs" / f"{key}.json").unlink(missing_ok=True)
        await saver.adelete_thread(key)
        with db.connect(root) as conn:
            conn.execute("DELETE FROM pending_deletions WHERE id=?", (key,))
    except (OSError, sqlite3.Error):
        return False
    return True


async def delete_run(settings: Settings, session: Session, key: str) -> bool:
    validate_thread(key)
    root = settings.data_dir
    with db.connect(root) as conn:
        if key in session.history:
            deleted = conn.execute(
                "DELETE FROM runs WHERE id=? AND status IN ('completed','cancelled','failed')",
                (key,),
            )
            if not deleted.rowcount:
                raise HermesError("Run is not terminal")
            conn.execute("INSERT INTO deleted_runs (id) VALUES (?)", (key,))
            conn.execute("INSERT INTO pending_deletions (id) VALUES (?)", (key,))
        elif not conn.execute("SELECT 1 FROM pending_deletions WHERE id=?", (key,)).fetchone():
            raise HermesError("Unknown deletion")
    session.history.pop(key, None)
    return await cleanup_deleted(root, session.saver, key)


def enqueue(settings: Settings, key: str, goal: str) -> dict:
    validate_thread(key)
    _start(settings.data_dir, key, goal)
    data = Trace(settings, key, goal, sorted(READ_TOOLS)).data
    with db.connect(settings.data_dir) as conn:
        data["created_at"] = conn.execute(
            "SELECT created_at FROM runs WHERE id=?", (key,)
        ).fetchone()[0]
    return data


def terminate(settings: Settings, data: dict, exc: BaseException | None = None) -> None:
    if data.get("preservation_failed"):
        return
    if (settings.data_dir / "runs" / f"{data['id']}.json").exists():
        try:
            trace = _restore_row(settings, data["id"])
        except HermesError as error:
            data.update(preservation_failed=True, error=str(error))
            return
        data.update(trace.data)
    else:
        trace = Trace(settings, data["id"], data["goal"], [])
    trace.data = data
    error = str(exc) if isinstance(exc, HermesError) else f"Run failed: {type(exc).__name__}"
    data.update(
        status="failed" if exc else "cancelled",
        error=error if exc else "cancelled",
        pending=None,
        next_node=None,
        finished_at=datetime.now(UTC).isoformat(),
    )
    trace.approvals()
    trace.save()
    _update_row(settings.data_dir, data)


async def run(
    settings: Settings,
    thread_id: str,
    *,
    goal: str | None = None,
    yes: bool = False,
    deep: bool = False,
    decision: dict | None = None,
    ask: Callable[[dict], bool] | None = None,
    model: Any = None,
    tools: list[BaseTool] | None = None,
    session: Session | None = None,
    progress: Callable[[dict], None] | None = None,
    checkpointed: Callable[[dict], None] | None = None,
) -> dict:
    """Start with a goal, or resume from disk. Without a decision source, return at approval."""
    validate_thread(thread_id)
    load_settings()
    from langgraph.types import Command

    if goal is not None and deep:
        settings = settings.model_copy(update={"max_tool_calls": settings.deep_max_tool_calls})
    root = settings.data_dir
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}, "recursion_limit": 64}
    started = perf_counter()
    with nullcontext() if session else _exclusive(root, thread_id):
        if goal is not None and decision is not None:
            raise HermesError("A new run has no pending approval")
        if goal is not None and model is None:
            if not settings.xai_api_key or not settings.llm_model:
                raise HermesError("Missing XAI_API_KEY or HERMES_LLM_MODEL")
            model = get_chat_model(settings)
        if not session:
            _start(root, thread_id, goal)
        async with AsyncExitStack() as stack:
            saver = session.saver if session else await _saver(stack, root)
            pending = None
            command: Any = None
            if goal is None:
                trace = _restore_row(settings, thread_id)
                inspector = build_graph([], saver, settings=settings)
                snapshot = await inspector.aget_state(config)
                pending = _reconcile(trace, snapshot)
                try:
                    trace.save()
                except OSError as exc:
                    raise TraceBlocked("Unable to save recovered trace.") from exc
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
                command = {
                    "goal": goal,
                    "auto_approve": yes or settings.auto_approve,
                    "deep": deep,
                    "read_limit": settings.deep_max_tool_calls if deep else settings.max_tool_calls,
                }

            gaps = session.gaps if session else []
            if session:
                tools = session.tools
            if tools is None:
                try:
                    tools, gaps = await stack.enter_async_context(open_tools(settings))
                except Exception as exc:
                    if goal is not None:
                        trace = Trace(settings, thread_id, goal, sorted(READ_TOOLS))
                        trace.end(trace.begin("run", "startup"), "failed", error_code="mcp_startup")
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
                if session:
                    trace.data["created_at"] = session.history[thread_id].get("created_at")
                trace.event("run.started", goal=goal, **trace.data["llm"])
            if gaps:
                trace.data.setdefault("server_gaps", []).extend(gaps)
            graph = build_graph(tools, saver, model=model, settings=settings)
            data = trace.data
            trace.progress = progress
            with trace.activate():
                while True:
                    if pending:
                        if decision is not None:
                            approved = decision["approved"]
                            decision = None
                        elif yes and data.get("research_quality") != "partial":
                            approved = True
                        elif ask:
                            approved = ask(pending)
                        else:
                            break
                        answer = {"action_id": pending["action_id"], "approved": approved}
                        _decision(pending, answer)
                        trace.event("approval.resumed", tool_name=pending["tool_name"], **answer)
                        command = Command(
                            resume={
                                **answer,
                                "auto_approve": yes and data.get("research_quality") != "partial",
                            }
                        )
                    data.update(status="running", pending=None, error=None)
                    trace.save()
                    _update_row(root, data)
                    try:
                        with trace.executing():
                            async for checkpoint in graph.astream(
                                command, config, stream_mode="checkpoints", durability="sync"
                            ):
                                _snapshot(trace, checkpoint["values"])
                                trace.approvals()
                                if checkpoint["next"]:
                                    data["next_node"] = checkpoint["next"][0]
                                trace.save()
                                if checkpointed:
                                    checkpointed(data)
                            pending = _reconcile(trace, await graph.aget_state(config))
                    except UncertainWrite as exc:
                        data["error"] = f"Uncertain write {exc}; resume this thread to retry"
                        break
                    except asyncio.CancelledError:
                        if session:
                            # The scheduler distinguishes user cancellation from shutdown.
                            trace.save()
                            raise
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
