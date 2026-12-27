import asyncio
import hashlib
import json
import logging
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import Any

from hermes import observability, pricing, telemetry
from hermes.config import Settings
from hermes.graph import prompts
from hermes.mcp_runtime import tool_server

_current: ContextVar["Trace | None"] = ContextVar("trace", default=None)
_tokens = ("prompt_tokens", "completion_tokens")
_logger = logging.getLogger("hermes")


def _elapsed(start: float) -> int:
    return round((perf_counter() - start) * 1000)


def _payload(value: Any) -> Any:
    if isinstance(value, str):
        return value[:1200]
    if isinstance(value, list):
        return [_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: _payload(item) for key, item in value.items()}
    return value


def atomic_json(path: Path, data: dict, *, indent: int | None = None) -> None:
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(json.dumps(data, indent=indent, allow_nan=False).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class Trace:
    rebuilt = False
    progress: Callable[[dict], None] | None = None

    def __init__(self, settings: Settings, run_id: str, goal: str, reads: list[str]) -> None:
        self.settings = settings
        self.rates = pricing.load_rates(settings.pricing_file)
        if provider := settings._benchmark_provider:
            cards = self.rates.get("models", {})
            qualified = f"{provider}:{settings.llm_model}"
            if qualified in cards:
                cards[settings.llm_model] = cards[qualified]
            elif provider != "grok":
                cards.pop(settings.llm_model, None)
        self.segment: dict | None = None
        self.current_node: dict | None = None
        self.starts: dict[str, float] = {}
        self.path = settings.data_dir / "runs" / f"{run_id}.json"
        self.log = settings.data_dir / "logs" / "hermes.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        if not _logger.handlers:
            _logger.addHandler(logging.StreamHandler())
            _logger.propagate = False
        _logger.setLevel(settings.log_level.upper())
        texts = {
            "planner": prompts.planner(reads),
            "researcher": prompts.researcher(settings),
            "analyst": prompts.analyst(),
        }
        chars = sum(map(len, texts.values())) + len(goal) + settings.max_tool_calls * 500 + 8000
        self.data: dict[str, Any] = {
            "id": run_id,
            "trace_version": 2,
            "spans": [],
            "started_at": datetime.now(UTC).isoformat(),
            "goal": goal,
            "status": "running",
            "error": None,
            "llm": {
                "provider": settings._benchmark_provider or "grok",
                "model": settings.llm_model,
            },
            "prompt_hashes": {
                name: hashlib.sha256(text.encode()).hexdigest() for name, text in texts.items()
            },
            "nodes": [],
            "checker": {
                "facts_filled": 0,
                "briefs_added": 0,
                "watches_demoted": 0,
                "export_inserted": False,
                "needs_more_research_forced_false": False,
            },
            "plan": None,
            "notes": [],
            "analysis": None,
            "actions": [],
            "artifact_path": None,
            "tool_calls": [],
            "estimate": {"prompt_tokens": chars // 4, "method": "chars_div_4"},
            "usage": dict.fromkeys(_tokens),
        }

    @classmethod
    def restore(cls, settings: Settings, run_id: str) -> "Trace":
        trace = cls(settings, run_id, "", [])
        trace.data = observability.read_trace(trace.path)
        if "spans" not in trace.data:
            trace.data.update(spans=[], legacy=True)
        for span in trace.data["spans"]:
            if span["status"] == "running":
                span.update(status="interrupted", duration_ms=None)
        return trace

    def begin(self, kind: str, name: str, **fields: Any) -> dict:
        spans = self.data["spans"]
        parent = self.current_node or self.segment
        span = dict(
            id=uuid.uuid4().hex,
            sequence=len(spans) + 1,
            parent_id=parent["id"] if parent else None,
            kind=kind,
            name=name,
            started_at=datetime.now(UTC).isoformat(),
            status="running",
            **fields,
        )
        spans.append(span)
        if self.settings.otel_enabled:
            telemetry.start(self.data, span)
        self.starts[span["id"]] = perf_counter()
        return span

    def end(self, span: dict, status: str = "ok", **fields: Any) -> None:
        now = datetime.now(UTC)
        start = self.starts.pop(span["id"], None)
        duration = (
            _elapsed(start)
            if start is not None
            else max(
                0, round((now - datetime.fromisoformat(span["started_at"])).total_seconds() * 1000)
            )
        )
        span.update(status=status, finished_at=now.isoformat(), duration_ms=duration, **fields)
        if span["kind"] in ("model", "tool"):
            pricing.price(span, self.rates)
        if self.settings.otel_enabled:
            telemetry.emit(self.data, span, self.settings)

    def approvals(self, pending: dict | None = None) -> None:
        known = {s["action_id"]: s for s in self.data["spans"] if s["kind"] == "approval"}
        for action in self.data["actions"]:
            key = action["action_id"]
            mode = action.get("decision")
            wait = pending and pending["action_id"] == key
            if not mode and not wait and key not in known:
                continue
            span = known.get(key)
            if not span:
                span = self.begin("approval", action["tool_name"], action_id=key)
                span["status"] = "waiting"
                if self.segment is None and wait:
                    span["unknown_start"] = True
            if mode and span["status"] == "waiting":
                end = action.get("decided_at")
                span.update(
                    status="rejected" if action["status"] == "rejected" else "approved",
                    mode=mode,
                    finished_at=end,
                    duration_ms=None,
                )
                self.starts.pop(span["id"], None)
                if key not in known or span.get("unknown_start"):
                    span["started_at"] = end
                elif end:
                    delta = datetime.fromisoformat(end) - datetime.fromisoformat(span["started_at"])
                    span["duration_ms"] = max(0, round(delta.total_seconds() * 1000))
                if end and self.settings.otel_enabled:
                    telemetry.emit(self.data, span, self.settings)
            elif self.data["status"] in ("cancelled", "failed") and span["status"] == "waiting":
                self.end(span, self.data["status"])

    @contextmanager
    def executing(self) -> Iterator[None]:
        self.segment = self.begin("run", "execute" if not self.data["spans"] else "resume")
        self.save()
        try:
            yield
        except BaseException as exc:
            self.end(self.segment, _error(exc))
            raise
        else:
            self.end(
                self.segment, self.data["status"] if self.data["status"] != "running" else "stopped"
            )
        finally:
            self.segment = None
            self.save()

    def save(self) -> None:
        self.data["cost"] = observability.trace_cost(self.data, self.data["spans"])
        atomic_json(self.path, self.data)

    @contextmanager
    def activate(self) -> Iterator[None]:
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)

    def event(self, event: str, **fields: Any) -> None:
        record = {"ts": datetime.now(UTC).isoformat(), "event": event, "run_id": self.data["id"]}
        line = json.dumps({**record, **fields})
        with self.log.open("a", encoding="utf-8") as log:
            log.write(line + "\n")
        _logger.info(line)
        if self.progress and event.startswith(("node.", "llm.", "tool.")):
            finished = event.endswith(".finished")
            code = fields.get("error_code")
            update = {
                "event": event,
                "step_id": fields.get("step_id"),
                "ok": fields.get("ok", True) if finished else None,
            }
            if event.startswith("tool."):
                update["tool_name"] = fields["name"]
            elif event.startswith("node."):
                update["name"] = fields["name"]
            if code:
                update.update(ok=False, error_code=code)
            if finished:
                update["duration_ms"] = fields.get("duration_ms", fields.get("latency_ms"))
                for key in _tokens:
                    if fields.get(key) is not None:
                        update[key] = fields[key]
            self.progress(update)

    def _start(self, name: str, **fields: Any) -> None:
        nodes = self.data["nodes"]
        attempt = 1 + sum(n["name"] == name for n in nodes)
        self._started = perf_counter()
        self.current_node = self.begin("node", name, attempt=attempt, **fields)
        nodes.append(
            {
                "name": name,
                "attempt": attempt,
                "span_id": self.current_node["id"],
                "latency_ms": 0,
                **dict.fromkeys(_tokens),
                "schema_error": None,
            }
        )
        self.save()
        self.event("node.started", name=name, attempt=attempt)

    def _finish(self, status: str = "ok") -> None:
        entry = self.data["nodes"][-1]
        entry["latency_ms"] = _elapsed(self._started)
        assert self.current_node
        children = [s for s in self.data["spans"] if s["parent_id"] == self.current_node["id"]]
        self.end(
            self.current_node,
            "schema" if entry["schema_error"] else status,
            cost=pricing.totals(children),
            **{k: entry[k] for k in _tokens},
        )
        self.current_node = None
        self.event(
            "node.finished",
            name=entry["name"],
            attempt=entry["attempt"],
            latency_ms=entry["latency_ms"],
        )
        self.save()


@contextmanager
def node(name: str, **fields: Any) -> Iterator[None]:
    trace = _current.get()
    if not trace:
        yield
        return
    trace._start(name, **fields)
    status = "ok"
    try:
        yield
    except BaseException as exc:
        from langgraph.errors import GraphInterrupt

        status = "waiting" if isinstance(exc, GraphInterrupt) else _error(exc)
        raise
    finally:
        trace._finish(status)


def _error(exc: BaseException) -> str:
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return "upstream"


def model_timeout() -> float | None:
    trace = _current.get()
    return trace.settings.model_timeout_seconds if trace else None


@contextmanager
def llm_call(*, retry: bool = False, structured: bool = False) -> Iterator[dict]:
    trace = _current.get()
    if not trace:
        yield {}
        return
    nodes = trace.data["nodes"]
    if retry:
        previous = trace.current_node or {}
        trace._finish()
        trace._start(nodes[-1]["name"], retry=True, research_round=previous.get("research_round"))
    entry = nodes[-1]
    if retry:
        entry["schema_retry"] = True
    fields = trace.data["llm"].copy()
    fields["model"] = trace.settings.llm_model
    model = trace.begin("model", "structured" if structured else "research", retry=retry, **fields)
    fields["span_id"] = model["id"]
    trace.save()
    trace.event("llm.started", **fields)
    start = perf_counter()
    try:
        yield fields
    except BaseException as exc:
        entry["error_code"] = fields["error_code"] = _error(exc)
        raise
    finally:
        if any(fields.get(key) is None for key in _tokens):
            entry["usage_incomplete"] = True
        if "schema_error" in fields:
            entry["schema_error"] = fields.pop("schema_error")
            fields["error_code"] = "schema"
        for key in _tokens:
            if fields.get(key) is not None:
                entry[key] = (entry[key] or 0) + fields[key]
                baseline = trace.data.get("usage_baseline", {}).get(key)
                trace.data["usage"][key] = (baseline or 0) + sum(n[key] or 0 for n in nodes)
        trace.end(
            model,
            fields.get("error_code", "ok"),
            schema_error=entry["schema_error"],
            **{k: v for k, v in fields.items() if k != "span_id"},
        )
        trace.save()
        trace.event("llm.finished", latency_ms=_elapsed(start), **fields)


@contextmanager
def tool_call(
    name: str,
    *,
    action_id: str | None = None,
    research_round: int | None = None,
    model_id: str | None = None,
    step_id: str | None = None,
) -> Iterator[dict]:
    trace = _current.get()
    if not trace:
        yield {}
        return
    call: dict = {"name": name, "ok": None, "error_code": None, "payload": None, "duration_ms": 0}
    span = trace.begin(
        "tool",
        name,
        server=tool_server(name),
        access="write" if action_id else "read",
        source="actor" if action_id else "model" if model_id else "deterministic",
        model_id=model_id,
        step_id=step_id,
        action_id=action_id,
        research_round=research_round,
    )
    call["span_id"] = span["id"]
    trace.data["tool_calls"].append(call)
    if research_round is not None:
        call["research_round"] = research_round
    if action_id is not None:
        call.update(action_id=action_id, error_code="uncertain")
    trace.save()
    trace.event("tool.started", name=name, step_id=step_id)
    start = perf_counter()
    try:
        yield call
    except BaseException as exc:
        call["ok"] = None if action_id is not None else False
        code = _error(exc)
        if code != "upstream" or not call["error_code"]:
            call["error_code"] = code
        raise
    finally:
        call["duration_ms"] = _elapsed(start)
        call["payload"] = _payload(call["payload"])
        trace.end(
            span,
            "ok" if call["ok"] else "uncertain" if call["ok"] is None else "failed",
            error_code=call["error_code"],
            provider=call.get("provider"),
        )
        trace.save()
        trace.event(
            "tool.finished",
            name=name,
            ok=call["ok"],
            error_code=call["error_code"],
            duration_ms=call["duration_ms"],
        )


def intent_corrected(*, missing: bool) -> None:
    if trace := _current.get():
        trace.data["nodes"][-1]["intent_correction"] = (
            "missing_intent" if missing else "incorrect_intent"
        )


def benchmark_decision(**decision: Any) -> None:
    if (trace := _current.get()) and trace.settings._benchmark_provider:
        trace.data.setdefault("decisions", []).append(decision)


def checker_applied(*, demotions: dict[str, str], **counts: int | bool) -> None:
    if trace := _current.get():
        trace.data["nodes"][-1]["watch_demotions"] = demotions
        trace.end(
            trace.begin("checker", "checker"), counts=counts, demotions=list(demotions.values())
        )
        trace.data["checker"] = counts
        trace.event("checker.applied", **counts)
