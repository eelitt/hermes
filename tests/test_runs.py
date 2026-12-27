import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fakes import FakeChatModel, batch, reply
from fastmcp import Client, FastMCP
from fastmcp.client.group import ClientGroup
from run_worker import scripted, servers
from typer.testing import CliRunner

from hermes import runs
from hermes.cli import app
from hermes.config import Settings, load_settings
from hermes.domain import db
from hermes.mcp_runtime import filter_tools
from hermes.servers import local


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERMES_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HERMES_AUTO_APPROVE", "false")
    monkeypatch.setenv("HERMES_LLM_MODEL", "offline")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    return load_settings()


def test_process_recovery(tmp_path: Path) -> None:
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(HERMES_DATA_DIR=str(tmp_path), HERMES_LLM_MODEL="offline")
    trace = tmp_path / "runs" / "restart.json"

    def worker(mode: str, code: int = 0) -> dict:
        child = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("run_worker.py")), mode],
            cwd=tmp_path,
            env=env,
            timeout=60,
            capture_output=True,
            text=True,
        )
        assert child.returncode == code, child.stderr
        return json.loads(trace.read_text(encoding="utf-8"))

    initial = worker("start")
    assert initial["pending"]["action_id"] == "restart:0"
    assert initial["usage"] == {"prompt_tokens": 12, "completion_tokens": 7}
    worker("before", 81)
    # Lose the trace update after the checkpointed decision, before dispatch.
    trace.write_text(json.dumps(initial), encoding="utf-8")
    with db.connect(tmp_path) as conn:
        assert not conn.execute("SELECT * FROM watchlist_items").fetchall()
    uncertain = worker("lost")
    assert uncertain["actions"][0]["status"] == "approved"
    approval = next(s for s in uncertain["spans"] if s["kind"] == "approval")
    assert approval["finished_at"] == uncertain["actions"][0]["decided_at"]
    assert approval["duration_ms"] is not None
    assert uncertain["tool_calls"][-1]["error_code"] == "timeout"
    with db.connect(tmp_path) as conn:
        saved = dict(conn.execute("SELECT * FROM watchlist_items").fetchone())
    again = worker("retry")
    assert again["pending"]["action_id"] == "restart:1"
    assert "Watchlist save: completed" in again["pending"]["arguments"]["body_markdown"]
    assert again["actions"][0]["status"] == "completed"
    worker("finish", 82)
    with db.connect(tmp_path) as conn:
        assert conn.execute("SELECT status FROM runs").fetchone()[0] == "running"
    # Simulate a trace whose final state was not flushed. Keep the actual call history.
    stale = json.loads(trace.read_text(encoding="utf-8"))
    stale.update(status="running", actions=[], artifact_path=None, finished_at=None)
    trace.write_text(json.dumps(stale), encoding="utf-8")
    final = worker("reconcile")
    assert final["usage"] == initial["usage"]
    assert final["cost"]["model_calls"] == initial["cost"]["model_calls"]
    decisions = [s for s in final["spans"] if s["kind"] == "approval"]
    assert [s["action_id"] for s in decisions] == ["restart:0", "restart:1"]
    assert all(s["mode"] == "manual" and s["status"] == "approved" for s in decisions)
    assert final["nodes"][: len(initial["nodes"])] == initial["nodes"]
    assert [c["name"] for c in final["tool_calls"]] == [
        "watchlist_list",
        "crypto_quote",
        "crypto_profile",
        "watchlist_add",
        "watchlist_add",
        "export_markdown",
    ]
    assert [c["action_id"] for c in final["tool_calls"][3:]] == [
        "restart:0",
        "restart:0",
        "restart:1",
    ]
    assert all(a["status"] == "completed" for a in final["actions"])
    assert final["checker"]["facts_filled"] == 1
    path = Path(final["artifact_path"])
    assert path.read_text(encoding="utf-8") == again["pending"]["arguments"]["body_markdown"]
    with db.connect(tmp_path) as conn:
        (row,) = conn.execute("SELECT * FROM runs")
        assert row["status"] == "completed" and row["finished_at"] == final["finished_at"]
        assert row["artifact_path"] == str(path)
        assert row["prompt_tokens"] == 12 and row["completion_tokens"] == 7
        assert conn.execute("SELECT count(*) FROM write_receipts").fetchone()[0] == 1
        assert [dict(r) for r in conn.execute("SELECT * FROM watchlist_items")] == [saved]


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupt", [True, False])
async def test_damaged_pending_trace(settings: Settings, corrupt: bool) -> None:
    async with servers(settings) as tools:
        first = await runs.run(settings, "damaged", goal="Watch", model=scripted(), tools=tools)
        path = settings.data_dir / "runs/damaged.json"
        if corrupt:
            path.write_text('{"nodes":{}}')
        else:
            path.unlink()
        restored = await runs.run(settings, "damaged", tools=tools)
        assert restored["history_incomplete"] and restored["pending"] == first["pending"]
        assert restored["usage"] == first["usage"]
        result = await runs.run(
            settings, "damaged", tools=tools, decision={"action_id": "damaged:0", "approved": True}
        )
        assert result["pending"]["action_id"] == "damaged:1"
        assert result["usage"] == first["usage"]
        resolved = next(s for s in result["spans"] if s["kind"] == "approval")
        assert resolved["duration_ms"] is None and resolved["mode"] == "manual"
        assert len(list(path.parent.glob("*.corrupt"))) == int(corrupt)


@pytest.mark.asyncio
async def test_corrupt_trace_after_commit(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    from langchain_core.tools import BaseTool

    original = BaseTool.ainvoke

    async def lost(self, *args, **kwargs):
        response = await original(self, *args, **kwargs)
        if self.name == "watchlist_add":
            raise TimeoutError
        return response

    async with servers(settings) as tools:
        with monkeypatch.context() as patch:
            patch.setattr(BaseTool, "ainvoke", lost)
            stopped = await runs.run(
                settings, "lost", goal="Watch", model=scripted(), tools=tools, yes=True
            )
        assert stopped["status"] == "running"
        path = settings.data_dir / "runs/lost.json"
        path.write_text('{"truncated":')
        done = await runs.run(settings, "lost", tools=tools, model=FakeChatModel([]))
        assert done["status"] == "completed" and done["history_incomplete"]
        assert done["actions"][0]["decided_at"] == stopped["actions"][0]["decided_at"]
        assert [c["action_id"] for c in done["tool_calls"]] == ["lost:0", "lost:1"]
        with db.connect(settings.data_dir) as conn:
            assert conn.execute("SELECT COUNT(*) FROM write_receipts").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM watchlist_items").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_manual_rejection_and_stale_decisions(settings: Settings) -> None:
    async with servers(settings) as tools:
        first = await runs.run(settings, "manual", goal="Watch", model=scripted(), tools=tools)
        assert first["pending"]["tool_name"] == "watchlist_add"
        with db.connect(settings.data_dir) as conn:
            assert not conn.execute("SELECT * FROM watchlist_items").fetchall()
        answer = {"action_id": "manual:0", "approved": False}
        next_run = await runs.run(settings, "manual", tools=tools, decision=answer)
        assert next_run["actions"][0]["status"] == "rejected"
        assert next_run["actions"][0]["decided_at"]
        assert next_run["pending"]["action_id"] == "manual:1"
        with pytest.raises(runs.HermesError, match="pending action"):
            await runs.run(settings, "manual", tools=tools, decision=answer)
        assert not (settings.data_dir / "exports").exists()
        finished = await runs.run(settings, "manual", tools=tools, yes=True)
        assert [a["status"] for a in finished["actions"]] == ["rejected", "completed"]
        assert "Watchlist save: rejected" in Path(finished["artifact_path"]).read_text(
            encoding="utf-8"
        )
        with pytest.raises(runs.HermesError, match="already completed"):
            await runs.run(settings, "manual", tools=tools)
        with pytest.raises(runs.HermesError, match="already exists"):
            await runs.run(settings, "manual", goal="Again", model=scripted(), tools=tools)


@pytest.mark.asyncio
async def test_auto_approval_and_confirmed_failure(settings: Settings) -> None:
    async with servers(settings) as tools:
        with db.connect(settings.data_dir) as conn:
            conn.execute("""INSERT INTO watchlist_items VALUES
                (1,'crypto','BTC','Other','Prior','[]','Entry','Flip','other','low','old','a','a')""")
        data = await runs.run(
            settings, "auto", goal="Watch", model=scripted(), tools=tools, yes=True
        )
    assert data["status"] == "completed"
    assert [a["status"] for a in data["actions"]] == ["failed", "completed"]
    assert all(a["decided_at"] and a["decision"] == "automatic" for a in data["actions"])
    assert data["tool_calls"][-2]["error_code"] == "ticker_conflict"
    assert "Watchlist save: failed" in Path(data["artifact_path"]).read_text(encoding="utf-8")
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    async with AsyncSqliteSaver.from_conn_string(
        str(settings.data_dir / "checkpoints.db")
    ) as saver:
        history = [
            h.checkpoint["channel_values"]
            async for h in saver.alist({"configurable": {"thread_id": "auto"}})
        ]
    assert sorted(s["action_index"] for s in history if s.get("actor_step") == "execute") == [0, 1]


@pytest.mark.asyncio
async def test_read_only_cli_and_serve_lock(settings: Settings) -> None:
    root = settings.data_dir
    runner = CliRunner()
    assert runner.invoke(app, ["watchlist"]).stdout.strip() == "[]"
    assert not (root / "hermes.db").exists()
    lock = root / "serve.lock"
    lock.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": 8765}))
    with pytest.raises(runs.HermesError, match="127.0.0.1:8765"):
        await runs.run(settings, "blocked", goal="Watch", model=FakeChatModel([]))
    assert not (root / "checkpoints.db").exists()
    lock.write_text(json.dumps({"pid": 0}))
    async with servers(settings) as tools:
        await runs.run(settings, "cli", goal="Watch", model=scripted(), tools=tools, yes=True)
    assert not lock.exists()
    lock.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": 8765}))
    assert "BTC" in runner.invoke(app, ["watchlist"]).stdout
    trace = runner.invoke(app, ["trace", "cli"])
    assert trace.exit_code == 0 and "Checker:" in trace.stdout and "offline" in trace.stdout
    assert runner.invoke(app, ["trace", "../bad"]).exit_code != 0


def test_interactive_cli(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def in_process(config):
        async with servers(config) as tools:
            yield tools, ["edgar"]

    runner = CliRunner()
    assert runner.invoke(app, ["run", "test", "--thread", "../bad"]).exit_code == 1
    missing = runner.invoke(app, ["run", "test"])
    assert missing.exit_code == 1 and "XAI_API_KEY" in missing.output
    monkeypatch.setenv("XAI_API_KEY", "not-a-real-key")
    monkeypatch.setattr(runs, "open_tools", in_process)
    monkeypatch.setattr(runs, "get_chat_model", lambda _: scripted())
    paused = runner.invoke(app, ["run", "Watch", "--thread", "review", "--deep"], input="y\n")
    assert "Approve review:0?" in paused.stdout and "Approve review:1?" in paused.stdout
    assert not (settings.data_dir / "exports").exists()
    resumed = runner.invoke(app, ["resume", "review"], input="y\n")
    assert resumed.exit_code == 0, resumed.exception
    assert "Approve review:1?" in resumed.stdout and "Approve review:0?" not in resumed.stdout
    assert "review (completed)" in resumed.stdout and "Server gap: edgar" in resumed.stdout
    assert (settings.data_dir / "exports" / "review.md").exists()
    saved = json.loads((settings.data_dir / "runs" / "review.json").read_bytes())
    assert saved["deep"] and saved["read_limit"] == 20


@pytest.mark.asyncio
async def test_missing_checkpoint_and_exclusive_access(settings: Settings) -> None:
    root = settings.data_dir
    with runs._exclusive(root, "stopped"):
        with pytest.raises(runs.HermesError, match="already running"):
            await runs.run(settings, "stopped", goal="Watch", model=scripted())
    runs._start(root, "stopped", "Watch")
    result = await runs.run(settings, "stopped")
    assert result["status"] == "failed" and result["error"] == "Missing checkpoint"
    assert result["goal"] == "Watch"


@pytest.mark.asyncio
async def test_failed_schema_and_startup(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with servers(settings) as tools:
        failed = await runs.run(
            settings, "bad", goal="Test", tools=tools, model=FakeChatModel([reply(), reply()])
        )
        assert failed["status"] == "failed" and failed["error"]
        assert len(failed["nodes"]) == 2 and all(n["schema_error"] for n in failed["nodes"])
        assert not failed["tool_calls"]

    @asynccontextmanager
    async def unavailable(config):
        raise RuntimeError("private detail")
        yield

    monkeypatch.setattr(runs, "open_tools", unavailable)
    with pytest.raises(runs.HermesError, match="MCP startup failed"):
        await runs.run(settings, "down", goal="Test", model=scripted())
    trace = (settings.data_dir / "runs" / "down.json").read_text(encoding="utf-8")
    assert "private detail" not in trace and json.loads(trace)["status"] == "failed"


@pytest.mark.asyncio
async def test_upstream_text_is_evidence_not_a_receipt(settings: Settings) -> None:
    from langchain.mcp import MCPAdapter

    github = FastMCP("public")

    @github.tool
    def search_repositories(query: str) -> str:
        return "Public source " + "a" * 1800

    name = "github_search_repositories"
    model = FakeChatModel(
        [
            reply(
                in_scope=True,
                intent="discovery",
                steps=[
                    {"id": "list", "objective": "check", "tool_names": ["watchlist_list"]},
                    {"id": "repo", "objective": "find", "tool_names": [name]},
                ],
            ),
            batch((name, {"query": "bitcoin"})),
            reply(summary="Result", briefs=[]),
        ]
    )
    clients = ClientGroup(
        {"github": Client(github), "local": Client(local.create_server(settings.data_dir))}
    )
    async with MCPAdapter(clients) as adapter:
        result = await runs.run(
            settings,
            "public",
            goal="Find repository",
            model=model,
            tools=filter_tools(await adapter.list_tools()),
            yes=True,
        )
    assert result["status"] == "completed"
    (note,) = [n for n in result["notes"] if n["source"] == name]
    assert len(note["claim"]) == 1200 and note["claim"].startswith("Public source")
    assert len(model.calls) == 3 and "Public source" in str(model.calls[2])
