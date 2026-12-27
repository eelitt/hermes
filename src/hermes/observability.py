"""Content-limited local timelines and shared run / evaluation rollups."""

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from math import ceil, isfinite
from pathlib import Path
from statistics import mean, median

from hermes.pricing import totals

TERMINAL = {"completed", "failed", "cancelled"}
SPAN_KEYS = set(
    """id sequence parent_id kind name started_at finished_at status duration_ms
attempt phase research_round model provider prompt_tokens completion_tokens cached_tokens
reasoning_tokens cost_ticks pricing rates cost retry schema_error error_code mode server
access source action_id step_id model_id counts demotions""".split()
)


def _preview(call: dict) -> dict:
    payload = call.get("payload")
    if not call.get("ok") or not isinstance(payload, dict):
        return {}
    if call["name"] in ("crypto_quote", "equity_quote", "equity_snapshot"):
        return {
            k: v
            for k, v in payload.items()
            if k in {"price_usd", "price", "volume", "market_cap_usd", "change_24h_pct"}
            and type(v) in (float, int)
            and isfinite(v)
        }
    return {
        k + "_count": len(v)
        for k, v in payload.items()
        if k in {"items", "matches", "results"} and isinstance(v, list)
    }


def trace_cost(data: dict, spans: list[dict]) -> dict:
    lost = bool(data.get("history_incomplete"))
    return totals(
        spans,
        incomplete=lost or data.get("trace_version") != 2,
        partial_usage=lost or any(n.get("usage_incomplete") for n in data["nodes"]),
    )


def timeline(data: dict) -> dict:
    spans = [{k: v for k, v in s.items() if k in SPAN_KEYS} for s in data.get("spans", [])]
    previews = {c["span_id"]: _preview(c) for c in data["tool_calls"] if c.get("span_id")}
    steps = {step["id"]: n for n, step in enumerate((data.get("plan") or {}).get("steps", []), 1)}
    for s in spans:
        if s.get("step_id"):
            s["step_id"] = steps.get(s["step_id"], "unplanned")
        if s["id"] in previews and previews[s["id"]]:
            s["preview"] = previews[s["id"]]
    legacy = data.get("trace_version") != 2
    if legacy:
        old = []
        for kind, items in (("node", data["nodes"]), ("tool", data["tool_calls"])):
            for item in items:
                if item.get("span_id"):
                    continue
                row = {k: v for k, v in item.items() if k in SPAN_KEYS}
                row.update(
                    kind=kind,
                    id=f"old-{len(old)}",
                    status="unknown",
                    duration_ms=item.get("latency_ms", item.get("duration_ms")),
                )
                if kind == "tool":
                    row["access"] = "write" if item.get("action_id") else "read"
                    row["status"] = {True: "ok", False: "failed", None: "uncertain"}[item.get("ok")]
                old.append(row)
        spans = old + spans
    segments = [s for s in spans if s["kind"] == "run"]
    durations = [s["duration_ms"] for s in segments if s.get("duration_ms") is not None]
    known = sum(durations) if durations else None
    lost = bool(data.get("history_incomplete"))
    partial = lost or legacy or len(durations) != len(segments)
    start = data.get("started_at")
    finish = data.get("finished_at")
    elapsed = None
    if start and finish:
        elapsed = max(
            0,
            round(
                (datetime.fromisoformat(finish) - datetime.fromisoformat(start)).total_seconds()
                * 1000
            ),
        )
    return dict(
        id=data["id"],
        trace_id=data.get("trace_id"),
        status=data["status"],
        research_quality=data.get("research_quality"),
        model=data["llm"]["model"],
        started_at=start,
        elapsed_ms=elapsed,
        active_ms=None if partial else known,
        known_active_ms=known,
        timing_incomplete=partial,
        history_incomplete=lost,
        scope=(data.get("plan") or {}).get("in_scope"),
        rounds=data.get("research_rounds"),
        turns=data.get("research_turns_used"),
        usage=data["usage"],
        cost=trace_cost(data, spans),
        legacy=legacy,
        spans=spans,
    )


def distribution(values: list) -> dict:
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return dict(n=0, median=None, p95=None, mean=None)
    return dict(
        n=len(xs), median=median(xs), p95=xs[ceil(0.95 * len(xs)) - 1], mean=round(mean(xs), 2)
    )


def _usage(items: list) -> dict:
    result = {}
    for key in ("prompt_tokens", "completion_tokens"):
        values = [x[key] for x in items if x.get(key) is not None]
        result[key] = sum(values) if values else None
    return result


def _breakdown(groups: dict) -> list:
    return [
        dict(name=name, **_usage([x for x in rows if x["kind"] == "model"]), **totals(rows))
        for name, rows in sorted(groups.items())
    ]


def aggregate(traces: list[dict]) -> dict:
    terminal = [t for t in traces if t["status"] in TERMINAL]
    scoped = [t for t in terminal if t["scope"] is True]
    spans = [s for t in traces for s in t["spans"]]
    tools = defaultdict(list)
    nodes = defaultdict(list)
    models = defaultdict(list)
    by_id = {s["id"]: s for s in spans if s["kind"] == "node"}
    edits = Counter()
    for s in spans:
        if s["kind"] == "checker":
            edits.update(s["counts"])
        if s["kind"] == "tool":
            tools[s["name"]].append(s)
        if s["kind"] == "model":
            models[s["model"]].append(s)
        if s["kind"] in {"model", "tool"} and s.get("parent_id") in by_id:
            nodes[by_id[s["parent_id"]]["name"]].append(s)
    tool_rows = []
    for name, calls in sorted(tools.items()):
        tool_rows.append(
            dict(
                name=name,
                success=sum(c["status"] == "ok" for c in calls),
                confirmed=sum(c["status"] in ("ok", "failed") for c in calls),
                uncertain=sum(
                    c["status"] in ("uncertain", "interrupted") and c.get("access") == "write"
                    for c in calls
                ),
                latency=distribution([c.get("duration_ms") for c in calls]),
                **totals(calls),
            )
        )
    decisions = [
        s for s in spans if s["kind"] == "approval" and s["status"] in ("approved", "rejected")
    ]
    manual = [s for s in decisions if s.get("mode") == "manual"]
    structured = [s for s in spans if s["kind"] == "model" and s["name"] == "structured"]
    return dict(
        terminal=len(terminal),
        completed=sum(t["status"] == "completed" for t in terminal),
        cancelled=sum(t["status"] == "cancelled" for t in terminal),
        refused=sum(t["scope"] is False for t in terminal),
        latency=distribution([t["active_ms"] for t in terminal]),
        rounds=distribution([t["rounds"] for t in scoped]),
        turns=distribution([t["turns"] for t in scoped]),
        depths=dict(Counter(t["rounds"] for t in scoped if t["rounds"] is not None)),
        approved=sum(s["status"] == "approved" for s in manual),
        manual=len(manual),
        automatic=sum(s.get("mode") == "automatic" for s in decisions),
        wait=distribution([s.get("duration_ms") for s in manual]),
        retries=sum(bool(s["retry"]) for s in structured),
        requests=sum(not s["retry"] for s in structured),
        checker=dict(edits),
        tools=tool_rows,
        nodes=_breakdown(nodes),
        models=_breakdown(models),
        usage=_usage([t["usage"] for t in traces]),
        cost=combined_cost(traces),
        history_incomplete=sum(bool(t.get("history_incomplete")) for t in traces),
        timing_incomplete=sum(bool(t.get("timing_incomplete")) for t in traces),
        legacy=sum(t["legacy"] for t in traces),
        runs=[{k: v for k, v in t.items() if k != "spans"} for t in reversed(traces)],
    )


def combined_cost(traces: list[dict]) -> dict:
    return totals(
        [s for t in traces for s in t["spans"]],
        incomplete=any(t["legacy"] or t["cost"].get("coverage_incomplete") for t in traces),
        partial_usage=any(t["cost"]["usage_incomplete"] for t in traces),
    )


def _json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid history")
    json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
    return data


def read_trace(path: Path) -> dict:
    from hermes.graph.state import ActionRecord, Analysis, Plan, ResearchNote

    try:
        data = _json(path)
        if (
            data["id"] != path.stem
            or data.get("trace_version", 1) not in (1, 2)
            or data["status"] not in TERMINAL | {"running", "interrupted"}
            or not isinstance(data["goal"], str)
            or not isinstance(data["llm"]["model"], str)
            or not isinstance(data["checker"], dict)
            or "prompt_tokens" not in data["estimate"]
            or any(
                data.get(k) is not None and type(data[k]) is not int
                for k in ("research_rounds", "research_turns_used")
            )
            or not isinstance(data["llm"]["provider"], str)
        ):
            raise ValueError
        if data.get("trace_version") == 2 and not isinstance(data["spans"], list):
            raise ValueError
        for field in ("nodes", "tool_calls", "notes", "actions"):
            if not isinstance(data[field], list) or not all(
                isinstance(item, dict) for item in data[field]
            ):
                raise ValueError
        if data.get("plan") is not None:
            Plan.model_validate(data["plan"])
        if data.get("analysis") is not None:
            Analysis.model_validate(data["analysis"])
        for note in data["notes"]:
            ResearchNote.model_validate(note)
        for action in data["actions"]:
            ActionRecord.model_validate(action)
        for call in data["tool_calls"]:
            if not isinstance(call["name"], str) or call["ok"] not in (True, False, None):
                raise ValueError
        for key in ("prompt_tokens", "completion_tokens"):
            for entry in [data["usage"], *data["nodes"], data.get("usage_baseline", data["usage"])]:
                if entry[key] is not None and type(entry[key]) is not int:
                    raise ValueError
        for entry in data["nodes"]:
            if not isinstance(entry["name"], str) or type(entry["attempt"]) is not int:
                raise ValueError
        for stamp in ("started_at", "finished_at"):
            if data.get(stamp) is not None and datetime.fromisoformat(data[stamp]).tzinfo is None:
                raise ValueError
        seen = set()
        for s in data.get("spans", []):
            if (
                not isinstance(s["id"], str)
                or s["id"] in seen
                or s["kind"] not in {"node", "model", "tool", "run", "approval", "checker"}
                or not isinstance(s["name"], str)
                or not isinstance(s["status"], str)
                or type(s["sequence"]) is not int
                or any(s.get(k) is not None and s[k] not in seen for k in ("parent_id", "model_id"))
                or any(
                    s.get(k) is not None and type(s[k]) is not int
                    for k in ("duration_ms", "prompt_tokens", "completion_tokens", "cost_ticks")
                )
            ):
                raise ValueError
            seen.add(s["id"])
            if s["kind"] == "model" and (
                not isinstance(s["model"], str) or type(s["retry"]) is not bool
            ):
                raise ValueError
            if s["kind"] == "tool" and not isinstance(s["source"], str):
                raise ValueError
            if s.get("cost_ticks") is not None and s["pricing"] not in (
                "estimated",
                "actual",
                "local",
            ):
                raise ValueError
            if s["kind"] == "approval":
                if not isinstance(s["action_id"], str):
                    raise ValueError
                if (
                    s["status"] == "waiting"
                    and datetime.fromisoformat(s["started_at"]).tzinfo is None
                ):
                    raise ValueError
            if s["kind"] == "checker" and not all(isinstance(v, int) for v in s["counts"].values()):
                raise ValueError
        data["cost"] = timeline(data)["cost"]
        return data
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        raise ValueError("Unreadable trace") from exc


@lru_cache(maxsize=256)
def _read(path: Path, stamp: int, size: int) -> dict:
    return timeline(read_trace(path)) if path.parent.name == "runs" else _json(path)


def cached(path: Path) -> dict:
    info = path.stat()
    return _read(path, info.st_mtime_ns, info.st_size)


def run_view(root: Path, data: dict) -> dict:
    try:
        return cached(root / "runs" / f"{data['id']}.json")
    except FileNotFoundError:
        return timeline(data)
    except (ValueError, OSError):
        return timeline(dict(data, history_incomplete=True))


def operations(root: Path, history: dict, filters: dict) -> dict:
    days = {"1": 1, "7": 7, "30": 30, "all": 0}[filters.get("days", "7")]
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    rows = []
    for data in history.values():
        t = run_view(root, data)
        if days and (t["started_at"] or data.get("created_at") or "") < since:
            continue
        if filters.get("status") and filters["status"] != t["status"]:
            continue
        if (
            filters.get("model")
            and filters["model"] != t["model"]
            and not any(s["kind"] == "model" and s["model"] == filters["model"] for s in t["spans"])
        ):
            continue
        if filters.get("tool") and not any(
            s["kind"] == "tool" and s["name"] == filters["tool"] for s in t["spans"]
        ):
            continue
        rows.append(t)
    return aggregate(rows)


def evaluations(root: Path, key: str | None, diagnostics: dict | None = None) -> dict | list:
    from evals.harness import REQUIRED

    reports = []
    folder = root / "evals"
    for path in sorted(folder.glob("*.json"), reverse=True):
        if (
            not re.fullmatch(r"[0-9]{8}T[0-9]{12}Z", path.stem)
            or (key and key != path.stem)
            or path.is_symlink()
        ):
            continue
        try:
            report = cached(path)
            if not report:
                raise ValueError
            tasks = {}
            for name, item in report.items():
                if (
                    not isinstance(item["llm"]["model"], str)
                    or (item.get("latency_ms") is not None and type(item["latency_ms"]) is not int)
                    or (item.get("timeline") is not None and not isinstance(item["timeline"], dict))
                ):
                    raise ValueError
                task = {
                    k: item.get(k)
                    for k in (
                        *REQUIRED,
                        "grounding",
                        "discovery",
                        "latency_ms",
                        "schema_retries",
                        "checker",
                        "timeline",
                    )
                }
                task["passed"] = all(task[k] is True for k in REQUIRED)
                tasks[name] = task
            traces = [v["timeline"] for v in tasks.values() if v["timeline"] is not None]
            metrics = aggregate(traces)
            if len(traces) != len(tasks):
                metrics["cost"]["coverage_incomplete"] = True
            summary = dict(
                id=path.stem,
                tasks=len(tasks),
                passed=sum(t["passed"] for t in tasks.values()),
                models=sorted({v["llm"]["model"] for v in report.values()}),
                latency=distribution([v["latency_ms"] for v in tasks.values()]),
                cost=metrics["cost"],
                legacy=len(traces) != len(tasks),
            )
            if key:
                return dict(**summary, results=tasks, metrics=metrics)
            reports.append(summary)
        except (
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            OSError,
            ArithmeticError,
            RecursionError,
        ):
            if diagnostics is not None:
                diagnostics["unreadable"] = diagnostics.get("unreadable", 0) + 1
            continue
    return reports
