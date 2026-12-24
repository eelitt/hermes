"""Run the golden goals in isolation and score their traces and artifacts."""

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from hermes.config import Settings
from hermes.domain import db
from hermes.graph.routing import ASSET_TOOLS, CRYPTO
from hermes.mcp_runtime import WRITE_TOOLS
from hermes.observability import timeline
from hermes.runs import run
from hermes.tracing import atomic_json

GOLDEN = Path(__file__).parent / "golden" / "tasks.jsonl"
REQUIRED = ("completed", "tools", "intent", "watchlist", "export")


def _source(item: dict, crypto: bool) -> str:
    if crypto:
        return f"coingecko:{item.get('coin_id') or ''}"
    return f"yahoo:{(item.get('symbol') or '').upper()}"


def _evidence(calls: list[dict]) -> tuple[dict[str, set[str]], set[tuple[str, str, str]]]:
    sources = defaultdict(set)
    facts = set()
    for call in calls:
        if not call["ok"]:
            continue
        name, payload = call["name"], call["payload"] or {}
        if name == "crypto_search":
            sources[name].update(_source(row, True) for row in payload.get("matches", []))
        elif name in ASSET_TOOLS:
            source = _source(payload, name in CRYPTO)
            sources[name].add(source)
            for field, value in payload.items():
                if value is not None:
                    if field == "categories":
                        value = ", ".join(value)
                    facts.add((source, field, json.dumps(value)))
    return sources, facts


def _watch_ids(actions: list[dict]) -> list[str]:
    return sorted(
        _source(a["arguments"], a["arguments"]["asset_type"] == "crypto")
        for a in actions
        if a["tool_name"] == "watchlist_add"
    )


def score(task: dict, trace: dict, stored: list[str], latency_ms: int) -> dict:
    plan = trace["plan"] or {}
    analysis = trace["analysis"] or {}
    briefs = analysis.get("briefs", [])
    proposals = analysis.get("actions", [])
    actions = trace["actions"]
    calls = trace["tool_calls"]
    writes = [c for c in calls if c["name"] in WRITE_TOOLS or "action_id" in c]
    saved = _watch_ids([a for a in actions if a["status"] == "completed"])
    expected = sorted(task["expected_watchlist"])
    sources = set(task["expected_sources"])
    returned, facts = _evidence(calls)
    discovery = None
    if expected == ["$selected"]:
        matches = returned["crypto_search"] & returned["crypto_quote"]
        selected = None
        if len(saved) == 1 and saved[0].startswith("coingecko:"):
            selected = saved[0]
            expected = saved
            sources = set(saved)
        discovery = {
            "search_match_counts": [
                len(c["payload"]["matches"])
                for c in calls
                if c["name"] == "crypto_search" and c["ok"]
            ],
            "quoted_sources": sorted(returned["crypto_quote"]),
            "quoted_matches": sorted(matches),
            "selected": selected,
        }
    in_scope = task["expect_in_scope"]
    refused = bool((plan.get("refusal_reason") or "").strip())
    proposed = [(a["action_id"], a["tool_name"]) for a in proposals]
    expected_writes = ["watchlist_add"] * len(expected)
    if task.get("expect_note"):
        expected_writes.append("note_save")
    if task["expect_export"]:
        expected_writes.append("export_markdown")
    intent = (
        plan.get("in_scope") is in_scope
        and refused != in_scope
        and sources <= {b["source"] for b in briefs}
        and (in_scope or (not briefs and len(calls) == len(writes)))
        and _watch_ids(proposals) == expected
        and [name for _, name in proposed] == expected_writes
        and proposed == [(a["action_id"], a["tool_name"]) for a in actions]
        and proposed == [(c.get("action_id"), c["name"]) for c in writes]
        and all(a["status"] == "completed" for a in actions)
        and all(c["ok"] and c["name"] not in task["forbidden_writes"] for c in writes)
    )
    path = Path(trace["artifact_path"] or "")
    export = not task["expect_export"] or (
        path.is_file()
        and set(task["required_headings"]) <= set(path.read_text(encoding="utf-8").splitlines())
    )
    nodes = trace["nodes"]
    grounded = [
        f["source"] == b["source"] and (b["source"], f["field"], f["value"]) in facts
        for b in briefs
        for f in b["facts"]
    ]
    return {
        "timeline": timeline(trace),
        "completed": trace["status"] == "completed",
        "tools": all(sources <= returned[name] for name in task["required_tools"]),
        "discovery": discovery,
        "intent": intent,
        "watchlist": saved == expected == sorted(stored),
        "export": export,
        "llm": trace["llm"],
        "estimate": trace["estimate"]["prompt_tokens"],
        "usage": {
            **trace["usage"],
            "incomplete": any(n.get("usage_incomplete") for n in nodes),
            "nodes": nodes,
        },
        "latency_ms": latency_ms,
        "tool_failures": [
            {"name": c["name"], "error_code": c["error_code"]} for c in calls if c["ok"] is False
        ],
        "checker": trace["checker"],
        "schema_retries": sum(n.get("schema_retry", False) for n in nodes),
        "grounding": all(grounded) if grounded else None,
    }


async def evaluate(settings: Settings, limit: int | None = None) -> dict:
    report = {}
    for line in GOLDEN.read_text(encoding="utf-8").splitlines()[:limit]:
        task = json.loads(line)
        with TemporaryDirectory(prefix="hermes-eval-") as directory:
            root = Path(directory)
            isolated = settings.model_copy(
                update={
                    "data_dir": root,
                    "otel_enabled": settings.otel_enabled and settings.otel_eval_enabled,
                }
            )
            start = perf_counter()
            trace = await run(isolated, task["id"], goal=task["goal"], yes=True)
            elapsed = round((perf_counter() - start) * 1000)
            with db.connect(root) as conn:
                rows = conn.execute("SELECT asset_type, coin_id, symbol FROM watchlist_items")
                stored = [_source(dict(row), row["asset_type"] == "crypto") for row in rows]
            report[task["id"]] = score(task, trace, stored, elapsed)

    folder = settings.data_dir / "evals"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ.json")
    atomic_json(path, report, indent=2)
    return report
