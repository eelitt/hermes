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
    if data.get("error"):
        typer.echo(f"Error: {data['error']}")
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


def _execute(thread_id: str, goal: str | None, yes: bool) -> None:
    try:
        settings = load_settings()
        data = asyncio.run(run(settings, thread_id, goal=goal, yes=yes, ask=_confirm))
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
    thread: Annotated[str | None, typer.Option("--thread")] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Approve all writes for this run.")] = False,
) -> None:
    """Start a research run."""
    _execute(uuid.uuid4().hex if thread is None else thread, goal, yes)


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
        data = json.loads(path.read_text(encoding="utf-8"))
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
    for call in data["tool_calls"]:
        if not call["ok"]:
            typer.echo(f"Failed tool: {call['name']} ({call['error_code']})")
    typer.echo(f"Checker: {json.dumps(data['checker'])}")
