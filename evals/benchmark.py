"""Serial paid benchmarks, separate from the live golden harness."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any, Literal

from fastmcp import Client
from fastmcp.client.group import ClientGroup
from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt

from evals import harness, scenarios
from hermes import pricing
from hermes.config import Settings
from hermes.domain import db
from hermes.graph.nodes.analyst import analyst
from hermes.llm import get_chat_model
from hermes.mcp_runtime import filter_tools
from hermes.runs import run
from hermes.servers import local
from hermes.tracing import Trace, atomic_json, node

MODEL = re.compile(r"(grok|openai):[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
STAMP = re.compile(r"[0-9]{8}T[0-9]{12}Z")


def configure(settings: Settings, name: str) -> Settings:
    if not MODEL.fullmatch(name):
        raise ValueError("Use grok:<model-id> or openai:<model-id>")
    provider, model = name.split(":", 1)
    cfg = settings.model_copy(
        update=dict(llm_model=model, max_tool_calls=8, max_research_rounds=2, otel_enabled=False)
    )
    cfg._benchmark_provider = provider
    return cfg


def client(cfg: Settings) -> Any:
    if cfg._benchmark_provider == "grok":
        if not cfg.xai_api_key.strip():
            raise ValueError("Missing XAI_API_KEY")
        return get_chat_model(cfg)
    if not cfg.openai_api_key.strip():
        raise ValueError("Missing OPENAI_API_KEY")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI.model_validate(
        dict(
            model=cfg.llm_model,
            api_key=cfg.openai_api_key,
            timeout=cfg.model_timeout_seconds,
            max_retries=0,
        )
    )


async def graph_case(cfg: Settings, task: dict, model: Any) -> tuple[dict, dict]:
    from langchain.mcp import MCPAdapter

    group = ClientGroup(
        {"local": Client(local.create_server(cfg.data_dir)), "market": Client(scenarios.market())}
    )
    async with MCPAdapter(group) as adapter:
        trace = await run(
            cfg,
            task["id"],
            goal=task["goal"],
            model=model,
            yes=True,
            tools=filter_tools(await adapter.list_tools()),
        )
    with db.connect(cfg.data_dir) as conn:
        rows = conn.execute("SELECT asset_type, coin_id, symbol FROM watchlist_items")
        stored = [harness._source(row, row["asset_type"] == "crypto") for row in map(dict, rows)]
    return trace, harness.score(task, trace, stored, 0)


async def focus_case(cfg: Settings, task: dict, model: Any) -> tuple[dict, dict]:
    trace = Trace(cfg, task["id"], task["goal"], [])
    state = scenarios.focus_state(task)
    with trace.activate(), node("analyst", research_round=1):
        output = await analyst(state, model, cfg, task["id"])
    complete = "analysis" in output
    trace.data["status"] = "completed" if complete else "failed"
    return trace.data, dict(completed=complete)


def quality(task: dict, trace: dict, metrics: dict) -> dict:
    source_ok = False
    decisions = trace.get("decisions", [])
    for d in decisions:
        d["expected"] = task.get("retry", d["eligible"] and bool(d["missing"]))
        d["corrected"] = (
            d["requested"] != d["routed"]
            or d["demoted"] > 0
            or sorted(d["sources"]) != sorted(d["checked_sources"])
        )
    checks = {k: metrics[k] for k in harness.REQUIRED if k in metrics}
    if task.get("focus"):
        checks["decision"] = bool(decisions and decisions[-1]["requested"] == task["retry"])
        checks["gap"] = bool(
            decisions and set(decisions[-1]["gaps"]) == set(decisions[-1]["missing"])
        )
    elif task["expect_in_scope"]:
        expected = set(task["expected_sources"])
        if metrics["discovery"]:
            expected = {metrics["discovery"]["selected"]}
        source_ok = bool(
            decisions
            and set(decisions[-1]["sources"]) == expected
            and len(decisions[-1]["sources"]) == len(expected)
            and metrics["grounding"] is True
        )

    def count(values):
        return [sum(values), len(values)]

    return dict(
        passed=all(checks.values()),
        checks=checks,
        decisions=decisions,
        attribution=count([source_ok] if not task.get("focus") and task["expect_in_scope"] else []),
        coverage=count(
            [metrics["tools"]] if not task.get("focus") and task["expect_in_scope"] else []
        ),
        gaps=count([set(d["gaps"]) == set(d["missing"]) for d in decisions if d["missing"]]),
        false_gaps=sum(len(set(d["gaps"]) - set(d["missing"])) for d in decisions),
        research=count([d["requested"] == d["expected"] for d in decisions]),
        corrections=count([d["corrected"] for d in decisions]),
    )


async def attempt(settings: Settings, task: dict, model: Any) -> dict:
    with TemporaryDirectory(prefix="hermes-benchmark-") as directory:
        cfg = settings.model_copy(update={"data_dir": Path(directory)})
        start = perf_counter()
        execute = focus_case if task.get("focus") else graph_case
        trace, metrics = await execute(cfg, task, model)
        elapsed = round((perf_counter() - start) * 1000)
        calls = [s for s in trace["spans"] if s["kind"] == "model"]
        if any(s["status"] in ("timeout", "upstream", "interrupted") for s in calls):
            return dict(error="provider")
        if trace["status"] not in ("completed", "failed"):
            return dict(error="execution")
        cost = pricing.totals(calls)
        return dict(
            **quality(task, trace, metrics),
            latency_ms=elapsed,
            cost_ticks=None if cost["unpriced"] else cost["known_ticks"],
            estimated=bool(cost["estimated_calls"]),
            usage=trace["usage"],
            model_calls=len(calls),
            tool_calls=len(trace["tool_calls"]),
        )


type Count = tuple[NonNegativeInt, NonNegativeInt]
type Check = Literal["completed", "tools", "intent", "watchlist", "export", "decision", "gap"]


class PublicResult(BaseModel):
    id: str
    title: str
    model: str
    repeat: PositiveInt
    passed: bool
    checks: dict[Check, bool]
    attribution: Count
    coverage: Count
    gaps: Count
    false_gaps: NonNegativeInt
    research: Count
    corrections: Count
    latency_ms: NonNegativeInt
    cost_ticks: NonNegativeInt | None
    estimated: bool
    model_calls: NonNegativeInt
    tool_calls: NonNegativeInt


class PublicReport(BaseModel):
    id: str
    version: str
    fixtures: str
    scoring: str
    models: list[str] = Field(min_length=1)
    repeats: PositiveInt
    results: list[PublicResult] = Field(min_length=1)


def published(data: dict) -> dict:
    # Validate on publication and read. Never forward diagnostics or model text.
    report = PublicReport.model_validate(data)
    ids = {row.id for row in report.results}
    pairs = {(row.model, row.id, row.repeat) for row in report.results}
    if (
        len(pairs) != len(report.results)
        or len(pairs) != len(ids) * len(report.models) * report.repeats
        or any(not MODEL.fullmatch(name) for name in report.models)
        or any(
            row.model not in report.models or row.repeat > report.repeats for row in report.results
        )
        or (report.version == "1" and len(ids) != 20)
    ):
        raise ValueError("Incomplete report")
    return report.model_dump(mode="json")


async def benchmark(
    settings: Settings,
    names: list[str],
    repeats: int = 1,
    limit: int | None = None,
    simulate: Callable[[str, dict], Any] | None = None,
    confirm: Callable[[int], None] | None = None,
) -> dict:
    tasks = scenarios.suite()[:limit]
    if not names or len(set(names)) != len(names) or repeats < 1 or not tasks:
        raise ValueError("Select distinct models and at least one task and repetition.")
    configs = {name: configure(settings, name) for name in names}
    clients = {} if simulate else {name: client(cfg) for name, cfg in configs.items()}
    if not simulate:
        if not confirm:
            raise ValueError("Paid benchmarks require confirmation.")
        confirm(len(tasks) * len(names) * repeats)
    root = settings.data_dir
    folder = root / "benchmarks"
    folder.mkdir(parents=True, exist_ok=True)
    key = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = folder / f"{key}.json"
    data: dict = dict(
        id=key,
        version=scenarios.VERSION,
        fixtures=scenarios.FIXTURES,
        scoring=scenarios.SCORING,
        models=names,
        repeats=repeats,
        tasks=tasks,
        limited=limit is not None,
        simulated=bool(simulate),
        configuration=dict(
            rounds=2,
            reads=8,
            timeout=settings.model_timeout_seconds,
            grok_temperature=settings.llm_temperature,
            grok_reasoning=settings.llm_reasoning_effort,
            openai="provider defaults",
        ),
        status="incomplete",
        results=[],
    )
    atomic_json(path, data)
    for name, cfg in configs.items():
        for repeat in range(1, repeats + 1):
            for task in tasks:
                model = simulate(name, task) if simulate else clients[name]
                try:
                    row = await attempt(cfg, task, model)
                except Exception as exc:
                    from openai import APIError

                    row = dict(
                        error="provider"
                        if isinstance(exc, (APIError, TimeoutError))
                        else "execution"
                    )
                data["results"].append(
                    dict(id=task["id"], title=task["title"], model=name, repeat=repeat, **row)
                )
                atomic_json(path, data)
    failed = any("error" in r for r in data["results"])
    data["status"] = "failed" if failed else "complete"
    atomic_json(path, data)
    if not failed and limit is None and not simulate:
        reports = root / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        atomic_json(reports / path.name, published(data))
    return data


def history(root: Path, kind: str, key: str | None) -> dict | list | None:
    folder = root / kind
    items = []
    for path in sorted(folder.glob("*.json"), reverse=True):
        if not STAMP.fullmatch(path.stem) or (key and key != path.stem) or path.is_symlink():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["id"] != path.stem or not isinstance(data["results"], list):
                continue
            if kind == "reports":
                data = published(data)
            if key:
                return data
            items.append(
                {k: data[k] for k in ("id", "version", "fixtures", "scoring", "models", "repeats")}
                | dict(
                    status=data.get("status", "published"),
                    count=len(data["results"]),
                    limited=data.get("limited", False),
                    simulated=data.get("simulated", False),
                )
            )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return None if key else items
