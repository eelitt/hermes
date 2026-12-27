import asyncio
import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from hermes.config import load_settings
from hermes.observability import read_trace
from hermes.pricing import TICKS
from hermes.runs import HermesError, run, validate_thread

app = typer.Typer(add_completion=False)


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    """Hermes: local stock and crypto research."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


def _confirm(proposal: dict) -> bool:
    typer.echo(f"{proposal['action_id']} {proposal['tool_name']}: {proposal['reason']}")
    typer.echo(json.dumps(proposal["arguments"], ensure_ascii=False, indent=2))
    return typer.confirm(f"Approve {proposal['action_id']}?", default=False)


def _summary(data: dict, path: Path) -> None:
    typer.echo(f"Thread: {data['id']} ({data['status']})")
    typer.echo(f"Trace: {path}")
    typer.echo(f"Model: {data['llm']['provider']} / {data['llm']['model']}")
    usage = data["usage"]
    typer.echo(
        f"Tokens: estimated prompt {data['estimate']['prompt_tokens']}, "
        f"actual prompt {usage['prompt_tokens']}, completion {usage['completion_tokens']}"
    )
    cost = data.get("cost")
    if data.get("history_incomplete"):
        typer.echo("Incomplete trace history. Totals cover known calls only.")
    if cost and data.get("trace_version") == 2:
        actual = f"${cost['actual_ticks'] / TICKS:.10f}" if cost["reported_calls"] else "n/a"
        estimate = f"${cost['estimated_ticks'] / TICKS:.10f}" if cost["estimated_calls"] else "n/a"
        known = (
            f"${cost['known_ticks'] / TICKS:.10f}" if cost["known_ticks"] is not None else "unknown"
        )
        typer.echo(
            f"USD: known {known}, actual {actual}, estimated {estimate}, "
            f"unpriced {cost['unpriced']}/{cost['calls']}"
        )
        if cost["usage_incomplete"]:
            typer.echo("Partial token usage")
    else:
        typer.echo("Cost unavailable")
    if data.get("error"):
        typer.echo(f"Error: {data['error']}")
    if data.get("research_quality") in ("partial", "insufficient_evidence"):
        typer.echo(
            "Partial research" if data["research_quality"] == "partial" else "Research unsuccessful"
        )
        for reason in data["quality_reasons"]:
            typer.echo(f"- {reason}")
    plan = data.get("plan") or {}
    if plan.get("in_scope") is False:
        reason = plan.get("refusal_reason") or "Hermes only researches crypto and public equities."
        typer.echo(reason)
    for gap in data.get("server_gaps", []):
        typer.echo(f"Server gap: {gap}")
    for action in data.get("actions", []):
        if action["status"] == "failed":
            typer.echo(f"Failed {action['action_id']} {action['tool_name']}: {action['result']}")
    if data.get("artifact_path"):
        typer.echo(f"Export: {data['artifact_path']}")


def _execute(thread_id: str, goal: str | None, yes: bool, deep: bool = False) -> None:
    try:
        settings = load_settings()
        data = asyncio.run(run(settings, thread_id, goal=goal, yes=yes, deep=deep, ask=_confirm))
    except (HermesError, OSError, sqlite3.Error, ValidationError) as exc:
        typer.echo(
            str(exc) if isinstance(exc, HermesError) else f"Startup error: {type(exc).__name__}",
            err=True,
        )
        raise typer.Exit(1) from exc
    _summary(data, settings.data_dir / "runs" / f"{thread_id}.json")
    if data["status"] != "completed":
        raise typer.Exit(1)


@app.command("run")
def start(
    goal: str,
    deep: Annotated[bool, typer.Option("--deep", help="Use the deeper research budget.")] = False,
    thread: Annotated[str | None, typer.Option("--thread")] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Approve all writes for this run.")] = False,
) -> None:
    """Start a research run."""
    _execute(uuid.uuid4().hex if thread is None else thread, goal, yes, deep)


@app.command()
def resume(
    thread_id: str,
    yes: Annotated[bool, typer.Option("--yes", help="Approve all remaining writes.")] = False,
) -> None:
    """Continue a pending decision or stopped run."""
    _execute(thread_id, None, yes)


@app.command()
def eval(limit: Annotated[int | None, typer.Option(min=1)] = None) -> None:
    """Run paid live evaluations, auto-approving writes in isolated directories."""
    from evals.harness import REQUIRED, evaluate

    try:
        report = asyncio.run(evaluate(load_settings(), limit))
    except (HermesError, OSError, sqlite3.Error, ValidationError) as exc:
        typer.echo(
            str(exc) if isinstance(exc, HermesError) else f"Evaluation error: {type(exc).__name__}",
            err=True,
        )
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(report, indent=2))
    if not all(result[key] for result in report.values() for key in REQUIRED):
        raise typer.Exit(1)


@app.command()
def benchmark(
    model: Annotated[list[str], typer.Option("--model")],
    repeats: Annotated[int, typer.Option(min=1)] = 1,
    limit: Annotated[int | None, typer.Option(min=1)] = None,
) -> None:
    """Compare paid models on synthetic inputs. Full runs publish locally."""
    from evals.benchmark import benchmark as execute

    def confirm(count: int) -> None:
        visibility = "Developer view only" if limit is not None else "publishes to local users"
        typer.confirm(
            f"{count} paid scenarios, potentially multiple calls each ({visibility}). Continue?",
            abort=True,
        )

    try:
        report = asyncio.run(execute(load_settings(), model, repeats, limit, confirm=confirm))
    except (ValidationError, OSError) as exc:
        typer.echo(f"Benchmark setup or storage error ({type(exc).__name__})", err=True)
        raise typer.Exit(1) from exc
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    passed = sum(r.get("passed", False) for r in report["results"])
    typer.echo(f"{report['id']} {report['status']} — {passed}/{len(report['results'])} passed")
    if passed != len(report["results"]):
        raise typer.Exit(1)


@app.command()
def serve() -> None:
    """Serve the local operator UI and run API."""
    import secrets

    import uvicorn

    from hermes.api import address, create_app

    settings = load_settings()
    try:
        host = address(settings)
    except ValueError as exc:
        raise typer.BadParameter("Use a loopback IP address and valid UI port") from exc
    token = secrets.token_urlsafe(32)
    typer.echo(f"Hermes: http://{host}\nOperator token: {token}")
    uvicorn.run(
        create_app(settings, token),
        host=settings.ui_host,
        port=settings.ui_port,
        proxy_headers=False,
        access_log=False,
        timeout_graceful_shutdown=3,
    )


@app.command()
def watchlist() -> None:
    """Show saved assets without starting the graph."""
    path = load_settings().data_dir / "hermes.db"
    rows = []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            for row in conn.execute(
                "SELECT * FROM watchlist_items ORDER BY updated_at DESC, id DESC"
            ):
                item = dict(row)
                item["risks"] = json.loads(item.pop("risks_json"))
                rows.append(item)
    typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))


@app.command()
def trace(thread_id: str) -> None:
    """Diagnose a run from its trace alone."""
    try:
        validate_thread(thread_id)
        path = load_settings().data_dir / "runs" / f"{thread_id}.json"
        data = read_trace(path)
    except (HermesError, OSError, ValueError) as exc:
        typer.echo("Invalid thread ID or unreadable trace", err=True)
        raise typer.Exit(1) from exc
    _summary(data, path)
    for entry in data["nodes"]:
        typer.echo(
            f"{entry['name']} #{entry['attempt']}: prompt {entry['prompt_tokens']}, "
            f"completion {entry['completion_tokens']}"
        )
        if entry.get("schema_error"):
            typer.echo(f"Schema error: {entry['schema_error']}")
    spans = data.get("spans", [])
    sequence = {s["id"]: s["sequence"] for s in spans}
    for span in spans:
        if span["kind"] in ("model", "tool"):
            ticks = span.get("cost_ticks")
            price = "unknown" if ticks is None else f"${ticks / TICKS:.10f} {span['pricing']}"
            detail = f"tokens {span.get('prompt_tokens')}/{span.get('completion_tokens')}"
            if span["kind"] == "tool":
                detail = (
                    f"model #{sequence[span['model_id']]}"
                    if span.get("model_id")
                    else span["source"]
                )
            typer.echo(
                f"#{span['sequence']} {span['name']} {span['status']} "
                f"{span.get('duration_ms')} ms {price} "
                f"{detail}"
            )
    for call in data["tool_calls"]:
        if not call["ok"]:
            typer.echo(f"Failed tool: {call['name']} ({call.get('error_code')})")
    typer.echo(f"Checker: {json.dumps(data['checker'])}")
