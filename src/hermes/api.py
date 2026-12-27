"""Loopback operator API. One event loop owns the queue and all decisions."""

import asyncio
import json
import sqlite3
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from hermes import observability, runs
from hermes.config import Settings
from hermes.domain import db

STAGES = {
    "planner": "planning",
    "researcher": "researching",
    "analyst": "analyzing",
    "actor": "analyzing",
}
TERMINAL = {"completed": "done", "cancelled": "cancelled", "failed": "failed"}
MESSAGES = {
    "invalid_input": (400, "Invalid input."),
    "unauthorized": (401, "Reload the operator page to authenticate."),
    "forbidden_host": (403, "Host not allowed."),
    "forbidden_origin": (403, "Origin not allowed."),
    "not_found": (404, "Run or export not found."),
    "approval_mismatch": (409, "This decision does not match the pending action."),
    "queue_full": (409, "The run queue is full."),
    "not_resumable": (409, "Only stopped runs can resume."),
    "trace_blocked": (409, "Could not preserve damaged trace. Check file access."),
    "delete_failed": (503, "Deletion failed. Check database access and retry."),
    "not_deletable": (409, "Only finished research can be deleted."),
    "not_cancellable": (409, "The run has already finished."),
}


class Problem(Exception):
    def response(self) -> JSONResponse:
        code = str(self)
        status, message = MESSAGES[code]
        return JSONResponse({"ok": False, "error": {"code": code, "message": message}}, status)


def address(settings: Settings) -> str:
    host = ip_address(settings.ui_host)
    if not host.is_loopback or not 1 <= settings.ui_port <= 65535:
        raise ValueError("Invalid loopback address or port")
    name = f"[{host}]" if host.version == 6 else str(host)
    return f"{name}:{settings.ui_port}"


class Guard:
    def __init__(self, app: ASGIApp, host: str, token: str):
        self.app, self.host, self.token = app, host, token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            headers = request.headers
            error = None
            if headers.getlist("host") != [self.host]:
                error = "forbidden_host"
            elif any(
                o not in (f"http://{self.host}", "http://127.0.0.1:5173")
                for o in headers.getlist("origin")
            ):
                error = "forbidden_origin"
            elif (
                scope["path"].startswith(("/runs", "/watchlist", "/observability", "/evaluations"))
                and request.cookies.get("hermes_token") != self.token
                and headers.get("authorization") != f"Bearer {self.token}"
            ):
                error = "unauthorized"
            if error:
                await Problem(error).response()(scope, receive, send)
                return
        await self.app(scope, receive, send)


class Operator:
    def __init__(self, settings: Settings, session: runs.Session, model: Any):
        self.settings, self.session, self.model = settings, session, model
        self.history = session.history
        self.queue: dict[str, dict] = {}
        self.task: asyncio.Task | None = None
        self.listeners: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self.closing = False
        self.cancelling: set[str] = set()
        self.deleting: set[str] = set()

    def snapshot(self, key: str) -> dict:
        if key not in self.history:
            raise Problem("not_found")
        data = self.history[key]
        position = list(self.queue).index(key) if key in self.queue else None
        status = data["status"]
        node = data.get("next_node")
        if position is not None:
            stage = "queued" if position else STAGES.get(node or "", "planning")
            status = "running"
        elif status == "interrupted":
            stage = "awaiting_approval"
        else:
            stage = TERMINAL.get(status, "stopped")
        result = {
            field: data.get(field)
            for field in (
                "id",
                "goal",
                "deep",
                "read_limit",
                "created_at",
                "started_at",
                "finished_at",
                "plan",
                "analysis",
                "research_quality",
                "quality_reasons",
                "actions",
                "artifact_path",
                "error",
                "llm",
                "estimate",
                "usage",
                "checker",
            )
        }
        analysis = data.get("analysis") or {}
        if analysis.get("research_quality"):
            result.update(
                research_quality=analysis["research_quality"],
                quality_reasons=analysis.get("quality_reasons", []),
            )
        elif (
            status == "completed"
            and analysis
            and (data.get("plan") or {}).get("in_scope")
            and not analysis.get("briefs")
            and not analysis.get("findings")
            and any(n.get("tool") == "search_web" and n.get("kind") == "gap" for n in data["notes"])
            and not any(
                n.get("kind") == "fact" and not n["source"].startswith(("attempt:", "watchlist:"))
                for n in data["notes"]
            )
        ):
            # Suppress unsupported conclusions without changing saved reports.
            result.update(
                research_quality="insufficient_evidence",
                quality_reasons=["Web search failed", "No usable market data"],
                analysis={
                    **analysis,
                    "summary": "No sources support the conclusion in this historical report.",
                },
            )
        result.update(
            status=status,
            stage=stage,
            next_node=node,
            queue_position=position,
            research_rounds=data.get("research_rounds", 0),
            pending_interrupt=data.get("pending") if status == "interrupted" else None,
            notes=[{k: v for k, v in note.items() if k != "metadata"} for note in data["notes"]],
        )
        return result

    def publish(self, key: str, progress: dict | None = None) -> None:
        if listeners := self.listeners.get(key):
            event = ("progress", progress) if progress else ("snapshot", self.snapshot(key))
            for listener in listeners:
                listener.put_nowait(event)

    async def events(self, key: str) -> AsyncIterator[str]:
        listener = asyncio.Queue()
        self.listeners[key].add(listener)
        try:
            name, data = "snapshot", self.snapshot(key)
            while True:
                yield f"event: {name}\ndata: {json.dumps(data)}\n\n"
                if name == "snapshot" and data["queue_position"] is None:
                    break
                name, data = await listener.get()
        finally:
            self.listeners[key].discard(listener)
            if not self.listeners[key]:
                del self.listeners[key]

    def schedule(self, key: str, **options: Any) -> dict:
        if len(self.queue) >= 21:
            raise Problem("queue_full")
        if "goal" in options:
            self.history[key] = runs.enqueue(self.settings, key, options["goal"])
            deep = options.get("deep", False)
            self.history[key].update(
                next_node="planner",
                deep=deep,
                read_limit=self.settings.deep_max_tool_calls
                if deep
                else self.settings.max_tool_calls,
            )
        self.queue[key] = options
        if self.task is None:
            self.dispatch()
        self.publish(key)
        return self.snapshot(key)

    def dispatch(self) -> None:
        if self.queue and not self.closing:
            key = next(iter(self.queue))
            self.task = asyncio.create_task(self.execute(key))
            self.task.add_done_callback(lambda task: self.finish(key, task))

    async def execute(self, key: str) -> dict:
        def checkpoint(data: dict) -> None:
            self.history[key] = data.copy()
            self.publish(key)

        options = self.queue[key]
        settings = self.settings.model_copy(update={"auto_approve": options.get("auto", False)})
        return await runs.run(
            settings,
            key,
            goal=options.get("goal"),
            deep=options.get("deep", False),
            decision=options.get("decision"),
            model=self.model,
            session=self.session,
            checkpointed=checkpoint,
            progress=lambda event: self.publish(key, event),
        )

    def finish(self, key: str, task: asyncio.Task) -> None:
        self.task = None
        del self.queue[key]
        if task.cancelled():
            if key in self.cancelling:
                runs.terminate(self.settings, self.history[key])
        elif exc := task.exception():
            if isinstance(exc, runs.TraceBlocked):
                self.history[key].update(preservation_failed=True, error=str(exc))
            else:
                runs.terminate(self.settings, self.history[key], exc)
        else:
            self.history[key] = task.result()
        self.publish(key)
        self.dispatch()
        for queued in self.queue:
            self.publish(queued)

    async def cancel(self, key: str) -> dict:
        if self.history[key]["status"] in TERMINAL or key in self.cancelling:
            raise Problem("not_cancellable")
        if self.task and key == next(iter(self.queue)):
            self.cancelling.add(key)
            try:
                task = self.task
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            finally:
                self.cancelling.remove(key)
        else:
            self.queue.pop(key, None)
            runs.terminate(self.settings, self.history[key])
            self.publish(key)
            for queued in self.queue:
                self.publish(queued)
        return self.snapshot(key)


async def body(request: Request) -> dict:
    try:
        value = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise Problem("invalid_input") from exc
    if not isinstance(value, dict):
        raise Problem("invalid_input")
    return value


def create_app(
    settings: Settings,
    token: str,
    *,
    tools: list[BaseTool] | None = None,
    model: Any = None,
    dist: Path | None = None,
) -> Starlette:
    host = address(settings)
    dist = dist or Path("web/dist")
    if dist.resolve().is_relative_to(
        settings.data_dir.resolve()
    ) or settings.data_dir.resolve().is_relative_to(dist.resolve()):
        raise ValueError("Keep the UI build separate from the data directory")

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with runs.serving(settings, tools) as session:
            operator = Operator(settings, session, model)
            app.state.operator = operator
            try:
                yield
            finally:
                operator.closing = True
                if task := operator.task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    async def index(request: Request) -> Response:
        path = dist / "index.html"
        response = (
            FileResponse(path)
            if path.is_file()
            else PlainTextResponse("Build the operator UI with npm ci and npm run build in web/.")
        )
        response.set_cookie("hermes_token", token, httponly=True, samesite="strict", path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    async def collection(request: Request) -> Response:
        op: Operator = request.app.state.operator
        if request.method != "POST":
            return JSONResponse([op.snapshot(key) for key in reversed(op.history)])
        data = await body(request)
        key, goal = data.get("id"), data.get("goal")
        deep = data.get("deep", False)
        auto = data.get("auto_approve", settings.auto_approve)
        if (
            not isinstance(key, str)
            or not isinstance(goal, str)
            or not goal.strip()
            or type(auto) is not bool
            or type(deep) is not bool
            or data.keys() - {"id", "goal", "auto_approve", "deep"}
        ):
            raise Problem("invalid_input")
        try:
            runs.validate_thread(key)
            if key in op.history:
                return JSONResponse(op.snapshot(key))
            return JSONResponse(op.schedule(key, goal=goal, auto=auto, deep=deep))
        except runs.HermesError as exc:
            raise Problem("invalid_input") from exc

    async def detail(request: Request) -> Response:
        op: Operator = request.app.state.operator
        key = request.path_params["key"]
        action = request.path_params.get("action")
        mutation = action in ("approval", "resume", "cancel", "delete")
        if mutation != (request.method == "POST"):
            return Response(status_code=405)
        decision = await body(request) if action == "approval" else {}
        if action == "delete":
            if key in op.deleting:
                raise Problem("not_deletable")
            if key in op.history:
                if op.snapshot(key)["status"] not in TERMINAL or key in op.queue:
                    raise Problem("not_deletable")
                if op.history[key].get("preservation_failed"):
                    raise Problem("trace_blocked")
            op.deleting.add(key)
            try:
                complete = await runs.delete_run(settings, op.session, key)
            except runs.HermesError as exc:
                raise Problem("not_found") from exc
            except (OSError, sqlite3.Error) as exc:
                raise Problem("delete_failed") from exc
            finally:
                op.deleting.discard(key)
            return Response(status_code=204 if complete else 202)
        snap = op.snapshot(key)
        if mutation and op.history[key].get("preservation_failed"):
            raise Problem("trace_blocked")
        match action:
            case "trace":
                result = observability.run_view(settings.data_dir, op.history[key])
                return JSONResponse(result, headers={"Cache-Control": "no-store"})
            case "events":
                return StreamingResponse(
                    op.events(key),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-store"},
                )
            case "export":
                with db.connect(settings.data_dir) as conn:
                    row = conn.execute(
                        "SELECT artifact_path FROM runs WHERE id=?", (key,)
                    ).fetchone()
                if not row or not row["artifact_path"]:
                    raise Problem("not_found")
                path = Path(row["artifact_path"]).resolve()
                if not path.is_relative_to(settings.data_dir.resolve()):
                    raise Problem("invalid_input")
                if not path.is_file():
                    raise Problem("not_found")
                return FileResponse(
                    path, media_type="text/markdown", headers={"X-Content-Type-Options": "nosniff"}
                )
            case "approval":
                if (
                    decision.keys() != {"action_id", "tool_name", "approved"}
                    or type(decision["approved"]) is not bool
                ):
                    raise Problem("invalid_input")
                pending = snap["pending_interrupt"]
                if not pending or any(
                    decision[k] != pending[k] for k in ("tool_name", "action_id")
                ):
                    raise Problem("approval_mismatch")
                snap = op.schedule(key, decision=decision)
            case "resume":
                if snap["stage"] != "stopped":
                    raise Problem("not_resumable")
                snap = op.schedule(key)
            case "cancel":
                snap = await op.cancel(key)
            case None:
                pass
            case _:
                raise Problem("not_found")
        return JSONResponse(snap)

    async def watchlist(request: Request) -> Response:
        params = request.query_params
        kind = params.get("asset_type", "")
        query = params.get("q", "").strip()
        try:
            offset = int(params.get("offset", "0"))
            limit = int(params.get("limit", "20"))
        except ValueError as exc:
            raise Problem("invalid_input") from exc
        if not (
            0 <= offset <= 2**31 - 1 and 1 <= limit <= 100 and kind in ("", "crypto", "equity")
        ):
            raise Problem("invalid_input")
        page = await asyncio.to_thread(
            db.watchlist_page, settings.data_dir, query, kind, offset, limit
        )
        return JSONResponse(page, headers={"Cache-Control": "no-store"})

    async def metrics(request: Request) -> Response:
        filters = dict(request.query_params)
        if filters.get("days", "7") not in {"1", "7", "30", "all"}:
            raise Problem("invalid_input")
        op: Operator = request.app.state.operator
        result = await asyncio.to_thread(
            observability.operations, settings.data_dir, op.history.copy(), filters
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def evaluations(request: Request) -> Response:
        key = request.path_params.get("key")
        diagnostics = {}
        result = await asyncio.to_thread(
            observability.evaluations, settings.data_dir, key, diagnostics
        )
        if key and not result:
            raise Problem("not_found")
        return JSONResponse(
            result,
            headers={
                "Cache-Control": "no-store",
                "X-Hermes-Unreadable-Reports": str(diagnostics.get("unreadable", 0)),
            },
        )

    async def benchmarks(request: Request) -> Response:
        from evals.benchmark import history

        kind = request.url.path.split("/")[2]
        result = await asyncio.to_thread(
            history, settings.data_dir, kind, request.path_params.get("key")
        )
        if result is None:
            raise Problem("not_found")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    async def problem(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, Problem)
        return exc.response()

    routes: list[Route | Mount] = [
        Route("/", index),
        Route("/observability/metrics", metrics),
        Route("/evaluations", evaluations),
        Route("/evaluations/benchmarks", benchmarks),
        Route("/evaluations/benchmarks/{key}", benchmarks),
        Route("/evaluations/reports", benchmarks),
        Route("/evaluations/reports/{key}", benchmarks),
        Route("/evaluations/{key}", evaluations),
        Route("/watchlist", watchlist),
        Route("/runs", collection, methods=["GET", "POST"]),
        Route("/runs/{key}", detail),
        Route("/runs/{key}/{action}", detail, methods=["GET", "POST"]),
    ]
    if dist.is_dir():
        routes.append(Mount("/", StaticFiles(directory=dist)))
    app = Starlette(routes=routes, lifespan=lifespan, exception_handlers={Problem: problem})
    app.add_middleware(Guard, host=host, token=token)
    return app
