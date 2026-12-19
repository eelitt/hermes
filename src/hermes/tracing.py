import asyncio
import hashlib
import json
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import Any

from hermes.config import Settings
from hermes.graph import prompts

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


class Trace:
    progress: Callable[[dict], None] | None = None

    def __init__(self, settings: Settings, run_id: str, goal: str, reads: list[str]) -> None:
        self.settings = settings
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
            "goal": goal,
            "status": "running",
            "error": None,
            "llm": {"provider": "grok", "model": settings.llm_model},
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
        trace.data = json.loads(trace.path.read_text(encoding="utf-8"))
        return trace

    def save(self) -> None:
        tmp = NamedTemporaryFile(dir=self.path.parent, delete=False)
        try:
            with tmp:
                tmp.write(json.dumps(self.data).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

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

    def _start(self, name: str) -> None:
        nodes = self.data["nodes"]
        attempt = 1 + sum(n["name"] == name for n in nodes)
        self._started = perf_counter()
        nodes.append(
            {
                "name": name,
                "attempt": attempt,
                "latency_ms": 0,
                **dict.fromkeys(_tokens),
                "schema_error": None,
            }
        )
        self.event("node.started", name=name, attempt=attempt)

    def _finish(self) -> None:
        entry = self.data["nodes"][-1]
        entry["latency_ms"] = _elapsed(self._started)
        self.event(
            "node.finished",
            name=entry["name"],
            attempt=entry["attempt"],
            latency_ms=entry["latency_ms"],
        )
        self.save()


@contextmanager
def node(name: str) -> Iterator[None]:
    trace = _current.get()
    if not trace:
        yield
        return
    trace._start(name)
    try:
        yield
    finally:
        trace._finish()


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
def llm_call(*, retry: bool = False) -> Iterator[dict]:
    trace = _current.get()
    if not trace:
        yield {}
        return
    nodes = trace.data["nodes"]
    if retry:
        trace._finish()
        trace._start(nodes[-1]["name"])
    entry = nodes[-1]
    if retry:
        entry["schema_retry"] = True
    fields = trace.data["llm"].copy()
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
                trace.data["usage"][key] = sum(n[key] or 0 for n in nodes)
        trace.event("llm.finished", latency_ms=_elapsed(start), **fields)
        trace.save()


@contextmanager
def tool_call(
    name: str, *, action_id: str | None = None, research_round: int | None = None
) -> Iterator[dict]:
    trace = _current.get()
    if not trace:
        yield {}
        return
    call: dict = {"name": name, "ok": None, "error_code": None, "payload": None, "duration_ms": 0}
    trace.data["tool_calls"].append(call)
    if research_round is not None:
        call["research_round"] = research_round
    if action_id is not None:
        call.update(action_id=action_id, error_code="uncertain")
        trace.save()
    trace.event("tool.started", name=name)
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
        trace.event(
            "tool.finished",
            name=name,
            ok=call["ok"],
            error_code=call["error_code"],
            duration_ms=call["duration_ms"],
        )
        trace.save()


def checker_applied(*, demotions: dict[str, str], **counts: int | bool) -> None:
    if trace := _current.get():
        trace.data["nodes"][-1]["watch_demotions"] = demotions
        trace.data["checker"] = counts
        trace.event("checker.applied", **counts)
