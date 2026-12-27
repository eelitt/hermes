import asyncio
import json
import os
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fakes import FakeChatModel, reply
from fastmcp import Client
from fastmcp.client.group import ClientGroup
from langchain_core.messages import BaseMessage
from run_worker import scripted, servers

from hermes import runs
from hermes.api import create_app
from hermes.config import Settings, load_settings
from hermes.domain import db
from hermes.graph.nodes import actor
from hermes.mcp_runtime import filter_tools
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio
TOKEN = "offline-process-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
GOAL = "Save bitcoin and ethereum to the watchlist."


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("HERMES_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HERMES_LLM_MODEL", "offline")
    monkeypatch.setenv("HERMES_AUTO_APPROVE", "true")
    return load_settings()


@asynccontextmanager
async def api(settings: Settings, tools, model, *, dist: Path | None = None):
    app = create_app(settings, TOKEN, tools=tools, model=model, dist=dist)
    origin = f"http://{settings.ui_host}:{settings.ui_port}"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=origin, headers=AUTH
        ) as client:
            yield client


def error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["ok"] is False and body["error"]["code"] == code
    assert body["error"]["message"]


async def settled(client: httpx.AsyncClient, path: str) -> dict:
    # ASGITransport buffers until the stream closes at the next non-live snapshot.
    async with asyncio.timeout(15):
        response = await client.get(f"{path}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    snapshots = []
    for frame in response.text.replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.split(":", 1) for line in frame.splitlines() if ":" in line)
        if "data" not in fields:
            continue
        data = json.loads(fields["data"])
        if fields["event"].strip() == "snapshot":
            assert data["id"] == path.split("/")[-1]
            snapshots.append(data)
        else:
            assert fields["event"].strip() == "progress"
            assert data["event"] in {
                "node.started",
                "node.finished",
                "llm.started",
                "llm.finished",
                "tool.started",
                "tool.finished",
            }
            assert not {"payload", "prompt", "messages", "arguments"} & data.keys()
    assert snapshots and snapshots[-1]["queue_position"] is None
    assert snapshots[-1] == (await client.get(path)).json()
    return snapshots[-1]


def decision(snapshot: dict, approved: bool = True) -> dict:
    assert snapshot["stage"] == "awaiting_approval"
    pending = snapshot["pending_interrupt"]
    return {
        "action_id": pending["action_id"],
        "tool_name": pending["tool_name"],
        "approved": approved,
    }


async def test_auth_origin_static_page_and_validation(settings: Settings, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("Hermes operator", encoding="utf-8")
    lock = settings.data_dir / "serve.lock"
    async with servers(settings) as tools, api(settings, tools, FakeChatModel([]), dist=dist) as c:
        assert json.loads(lock.read_text()) == {
            "pid": os.getpid(),
            "host": settings.ui_host,
            "port": settings.ui_port,
        }
        assert (await c.get("/runs")).json() == []
        error(await c.get("/", headers={"Host": "example.org"}), 403, "forbidden_host")
        error(
            await c.get("/runs", headers={"Origin": "https://example.org"}), 403, "forbidden_origin"
        )
        for origin in (str(c.base_url).rstrip("/"), "http://127.0.0.1:5173"):
            assert (await c.get("/runs", headers={"Origin": origin})).status_code == 200
        del c.headers["Authorization"]
        path = f"/runs/{uuid4().hex}"
        for url in ("/runs", "/watchlist", path, f"{path}/events", f"{path}/export"):
            error(await c.get(url), 401, "unauthorized")
        for url in ("/runs", f"{path}/approval", f"{path}/cancel", f"{path}/resume"):
            error(await c.post(url), 401, "unauthorized")
        error(await c.get("/runs", headers={"Authorization": "Bearer wrong"}), 401, "unauthorized")
        page = await c.get("/")
        assert page.text == "Hermes operator" and page.cookies["hermes_token"] == TOKEN
        cookie = page.headers["set-cookie"].lower()
        assert all(attr in cookie for attr in ("httponly", "samesite=strict", "path=/"))
        assert (await c.get("/runs")).status_code == 200
        for url in (path, f"{path}/events", f"{path}/export"):
            error(await c.get(url), 404, "not_found")
        error(await c.post("/runs", content=b"{"), 400, "invalid_input")
        error(await c.post("/runs", json={"id": uuid4().hex, "goal": ""}), 400, "invalid_input")
        assert (await c.get("/runs")).json() == []
    assert not lock.exists()


async def test_two_saves_stale_approval_and_export(settings: Settings) -> None:
    from langchain.mcp import MCPAdapter

    coins = {"bitcoin": "BTC", "ethereum": "ETH"}

    def quote(request: httpx.Request) -> httpx.Response:
        coin_id = request.url.path.split("/")[-1]
        return httpx.Response(
            200,
            json={
                "id": coin_id,
                "symbol": coins[coin_id].lower(),
                "name": coin_id.title(),
                "market_data": {"current_price": {"usd": 42}},
            },
        )

    names = ["crypto_quote", "crypto_profile"]
    plan = reply(
        in_scope=True,
        intent="price",
        save_requested=True,
        steps=[
            {"id": "list", "objective": "Check", "tool_names": ["watchlist_list"]},
            *[
                {"id": symbol, "objective": "Research", "asset": coin, "tool_names": names}
                for coin, symbol in coins.items()
            ],
        ],
    )
    analysis = reply(
        summary="Sourced",
        briefs=[
            {
                "source": f"coingecko:{coin}",
                "what_it_is": "Asset",
                "disposition": "watch",
                "thesis": "Demand",
                "risks": ["Risk"],
                "entry_criteria": "Check volume",
                "confidence": "medium",
                "confidence_basis": "Quote",
                "flip_if": "Demand falls",
            }
            for coin in coins
        ],
    )
    model = FakeChatModel(
        [plan, analysis]
    )
    root = settings.data_dir
    provider = market.create_server(settings, httpx.MockTransport(quote))
    group = ClientGroup({"local": Client(local.create_server(root)), "market": Client(provider)})
    run_id = uuid4().hex
    path = f"/runs/{run_id}"
    approval = f"{path}/approval"
    async with MCPAdapter(group) as adapter:
        tools = filter_tools(await adapter.list_tools())
        async with api(settings, tools, model) as c:
            start = {"id": run_id, "goal": GOAL, "auto_approve": False}
            assert (await c.post("/runs", json=start)).status_code == 200
            first = await settled(c, path)
            assert first["analysis"]["summary"] == "Sourced"
            assert first["notes"] and first["research_rounds"] == 1
            answer = decision(first)
            assert answer["tool_name"] == "watchlist_add"
            wrong = answer | {"tool_name": "export_markdown"}
            error(await c.post(approval, json=wrong), 409, "approval_mismatch")
            assert (await c.post(approval, json=answer)).status_code == 200
            second = await settled(c, path)
            next_answer = decision(second)
            assert next_answer["tool_name"] == "watchlist_add"
            assert next_answer["action_id"] != answer["action_id"]
            error(await c.post(approval, json=answer), 409, "approval_mismatch")
            assert (await c.get(path)).json() == second
            with db.connect(root) as conn:
                assert conn.execute("SELECT count(*) FROM watchlist_items").fetchone()[0] == 1
            assert (await c.post(approval, json=next_answer)).status_code == 200
            export = await settled(c, path)
            assert decision(export)["tool_name"] == "export_markdown"
            markdown = export["pending_interrupt"]["arguments"]["body_markdown"]
            error(await c.get(f"{path}/export"), 404, "not_found")
            assert (await c.post(approval, json=decision(export))).status_code == 200
            final = await settled(c, path)
            assert final["stage"] == "done" and final["status"] == "completed"
            assert [a["status"] for a in final["actions"]] == ["completed"] * 3
            assert Path(final["artifact_path"]).read_text(encoding="utf-8") == markdown
            page = (await c.get("/watchlist?limit=1")).json()
            assert page["has_more"] and len(page["items"]) == 1
            second_page = (await c.get("/watchlist?limit=1&offset=1")).json()
            assert not second_page["has_more"]
            assert second_page["items"][0]["symbol"] != page["items"][0]["symbol"]
            saved = (await c.get("/watchlist?q=btc&asset_type=crypto")).json()["items"]
            assert len(saved) == 1 and saved[0]["risks"] == ["Risk"]
            assert saved[0]["source_run_id"] == run_id
            assert not (await c.get("/watchlist?asset_type=equity")).json()["items"]
            error(await c.get("/watchlist?limit=0"), 400, "invalid_input")
            assert (await c.post("/watchlist")).status_code == 405
            download = await c.get(f"{path}/export")
            assert download.headers["content-type"].startswith("text/markdown")
            assert download.text == markdown
            error(await c.post(f"{path}/cancel"), 409, "not_cancellable")
            with db.connect(root) as conn:
                rows = conn.execute("SELECT symbol FROM watchlist_items")
                assert {row[0] for row in rows} == set(coins.values())
                outside = root.parent / "outside.md"
                outside.write_text("private")
                conn.execute("UPDATE runs SET artifact_path=? WHERE id=?", (str(outside), run_id))
            error(await c.get(f"{path}/export"), 400, "invalid_input")


async def test_out_of_scope_finishes_without_export(settings: Settings) -> None:
    run_id = uuid4().hex
    path = f"/runs/{run_id}"
    model = FakeChatModel([reply(in_scope=False, steps=[], refusal_reason="No trades")])
    async with servers(settings) as tools, api(settings, tools, model) as c:
        start = {"id": run_id, "goal": "Place a market order to buy NVDA.", "auto_approve": False}
        assert (await c.post("/runs", json=start)).status_code == 200
        final = await settled(c, path)
        assert final["status"] == "completed" and final["stage"] == "done"
        assert final["plan"]["in_scope"] is False
        assert final["plan"]["refusal_reason"] == "No trades"
        assert final["actions"] == [] and final["pending_interrupt"] is None
        assert final["artifact_path"] is None
        error(await c.get(f"{path}/export"), 404, "not_found")
        assert any(row["id"] == run_id for row in (await c.get("/runs")).json())


async def test_startup_reconciliation_reject_and_cancel(settings: Settings) -> None:
    root = settings.data_dir
    pending, missing, done = (uuid4().hex for _ in range(3))
    manual = settings.model_copy(update={"auto_approve": False})
    async with servers(settings) as tools:
        paused = await runs.run(manual, pending, goal=GOAL, model=scripted(), tools=tools)
        completed = await runs.run(settings, done, goal=GOAL, model=scripted(), tools=tools)
        runs._start(root, missing, GOAL)
        with db.connect(root) as conn:
            conn.execute("UPDATE runs SET status='running', artifact_path=NULL, finished_at=NULL")
        model = FakeChatModel([])
        async with api(settings, tools, model) as c:
            rows = {r["id"]: r for r in (await c.get("/runs")).json()}
            assert rows[missing]["stage"] == "failed"
            assert rows[done]["stage"] == "done"
            automatic = (await c.get(f"/runs/{done}/trace")).json()["spans"]
            assert sum(s.get("mode") == "automatic" for s in automatic) == 2
            assert rows[done]["artifact_path"] == completed["artifact_path"]
            assert rows[pending]["pending_interrupt"] == paused["pending"]
            path = f"/runs/{pending}"
            error(await c.post(f"{path}/resume"), 409, "not_resumable")
            reject = decision(rows[pending], False)
            assert (await c.post(f"{path}/approval", json=reject)).status_code == 200
            export = await settled(c, path)
            assert export["actions"][0]["status"] == "rejected"
            assert decision(export)["tool_name"] == "export_markdown"
            assert (await c.post(f"{path}/cancel")).json()["stage"] == "cancelled"
            error(await c.post(f"{path}/cancel"), 409, "not_cancellable")
            error(await c.get(f"{path}/export"), 404, "not_found")
            assert not (root / "exports" / f"{pending}.md").exists()
        async with api(settings, tools, model) as c:
            assert (await c.get(path)).json()["stage"] == "cancelled"
            history = (await c.get(f"{path}/trace")).json()["spans"]
            decisions = [s["status"] for s in history if s["kind"] == "approval"]
            assert decisions == ["rejected", "cancelled"]
            assert not model.calls


class BlockedPlanner(FakeChatModel):
    def __init__(self) -> None:
        super().__init__(list(scripted().script))
        self.entered = asyncio.Event()
        self.cancelled = asyncio.Event()

    async def ainvoke(self, messages: list[BaseMessage]):
        if not self.entered.is_set():
            self.entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled.set()
                raise
        return await super().ainvoke(messages)


async def test_queue_limit_cancel_and_stopped_resume(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stop(*args, **kwargs):
        raise RuntimeError("stopped before write")

    stopped = uuid4().hex
    path = f"/runs/{stopped}"
    model = BlockedPlanner()
    async with servers(settings) as tools:
        with monkeypatch.context() as patch:
            patch.setattr(actor, "_execute", stop)
            result = await runs.run(settings, stopped, goal=GOAL, tools=tools, model=scripted())
            assert result["status"] == "running"
        async with api(settings, tools, model) as c:
            before = (await c.get(path)).json()
            assert before["stage"] == "stopped" and before["next_node"] == "actor"
            active = uuid4().hex
            assert (await c.post("/runs", json={"id": active, "goal": GOAL})).status_code == 200
            await asyncio.wait_for(model.entered.wait(), 10)
            assert (await c.get(f"/runs/{active}")).json()["queue_position"] == 0
            waiting = [{"id": uuid4().hex, "goal": GOAL} for _ in range(20)]
            for position, start in enumerate(waiting, 1):
                queued = (await c.post("/runs", json=start)).json()
                assert queued["stage"] == "queued" and queued["queue_position"] == position
            assert not model.calls
            assert (await c.post("/runs", json=waiting[-1])).json() == queued
            extra = {"id": uuid4().hex, "goal": GOAL}
            error(await c.post("/runs", json=extra), 409, "queue_full")
            error(await c.get(f"/runs/{extra['id']}"), 404, "not_found")
            error(await c.post(f"{path}/resume"), 409, "queue_full")
            assert (await c.get(path)).json() == before
            for start in waiting[:-1]:
                cancelled = (await c.post(f"/runs/{start['id']}/cancel")).json()
                assert cancelled["stage"] == "cancelled" and cancelled["queue_position"] is None
            last = f"/runs/{waiting[-1]['id']}"
            assert (await c.get(last)).json()["queue_position"] == 1
            assert (await c.post(f"{path}/resume")).json()["queue_position"] == 2
            cancelled = (await c.post(f"/runs/{active}/cancel")).json()
            assert cancelled["stage"] == "cancelled" and model.cancelled.is_set()
            assert (await settled(c, last))["stage"] == "done"
            resumed = await settled(c, path)
            assert resumed["stage"] == "done"
            assert resumed["actions"][0]["action_id"] == result["actions"][0]["action_id"]
            assert len(model.calls) == 2


@pytest.mark.parametrize("export", [False, True])
async def test_read_analysis_does_not_authorize_saves(settings: Settings, export: bool) -> None:
    key = uuid4().hex
    path = f"/runs/{key}"
    async with servers(settings) as tools, api(settings, tools, scripted()) as c:
        await c.post("/runs", json={"id": key, "goal": GOAL, "auto_approve": False})
        review = await settled(c, path)
        assert review["analysis"]["briefs"][0]["symbol"] == "BTC"
        assert (await c.get(path)).json() == review
        with db.connect(settings.data_dir) as conn:
            assert not conn.execute("SELECT * FROM write_receipts").fetchall()
        await c.post(path + "/approval", json=decision(review, False))
        pending = await settled(c, path)
        assert decision(pending)["tool_name"] == "export_markdown"
        assert pending["analysis"] == review["analysis"]
        await c.post(path + "/approval", json=decision(pending, export))
        final = await settled(c, path)
        assert final["analysis"] == review["analysis"]
        assert bool(final["artifact_path"]) == export
        with db.connect(settings.data_dir) as conn:
            assert not conn.execute("SELECT * FROM watchlist_items").fetchall()
            assert conn.execute("SELECT count(*) FROM write_receipts").fetchone()[0] == 0
        if export:
            assert Path(final["artifact_path"]).is_file()


async def test_delete_finished_research(settings: Settings) -> None:
    key = uuid4().hex
    path = f"/runs/{key}"
    payload = {"id": key, "goal": GOAL, "auto_approve": False}
    async with servers(settings) as tools, api(settings, tools, scripted()) as c:
        await c.post("/runs", json=payload)
        pending = await settled(c, path)
        error(await c.post(path + "/delete"), 409, "not_deletable")
        await c.post(path + "/approval", json=decision(pending))
        export = await settled(c, path)
        await c.post(path + "/approval", json=decision(export))
        final = await settled(c, path)
        assert final["status"] == "completed"
        assert (await c.get(path + "/delete")).status_code == 405
        assert (await c.post(path + "/delete")).status_code == 204
        error(await c.get(path), 404, "not_found")
        assert not (settings.data_dir / "runs" / f"{key}.json").exists()
        with closing(sqlite3.connect(settings.data_dir / "checkpoints.db")) as conn:
            for table in ("checkpoints", "writes"):
                assert not conn.execute(
                    f"SELECT 1 FROM {table} WHERE thread_id=?", (key,)
                ).fetchone()
        assert Path(final["artifact_path"]).is_file()
        assert (await c.get("/watchlist")).json()["items"]
    async with servers(settings) as tools, api(settings, tools, scripted()) as c:
        assert (await c.get("/runs")).json() == []
        error(await c.post("/runs", json=payload), 400, "invalid_input")


@pytest.mark.parametrize("failure", ["database", "unlink", "checkpoint"])
async def test_recover_deletion(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    key = uuid4().hex
    path = f"/runs/{key}"
    trace = settings.data_dir / "runs" / f"{key}.json"
    async with servers(settings) as tools, api(settings, tools, scripted()) as c:
        await c.post("/runs", json={"id": key, "goal": GOAL, "deep": True, "auto_approve": False})
        review = await settled(c, path)
        assert review["read_limit"] == 20 and review["deep"] and review["started_at"]
        settings.deep_max_tool_calls = 9
        await c.post(path + "/approval", json=decision(review, False))
        pending = await settled(c, path)
        assert pending["read_limit"] == 20
        await c.post(path + "/approval", json=decision(pending, False))
        assert (await settled(c, path))["finished_at"]
        if failure == "database":
            with db.connect(settings.data_dir) as conn:
                conn.execute(
                    "CREATE TRIGGER fail_delete BEFORE INSERT ON pending_deletions "
                    "BEGIN SELECT RAISE(ABORT, 'fail'); END"
                )
            error(await c.post(path + "/delete"), 503, "delete_failed")
            assert (await c.get(path)).status_code == 200 and trace.is_file()
            with db.connect(settings.data_dir) as conn:
                conn.execute("DROP TRIGGER fail_delete")
            assert (await c.post(path + "/delete")).status_code == 204
        else:
            with monkeypatch.context() as patch:
                if failure == "unlink":
                    unlink = Path.unlink

                    def blocked(file, **kwargs):
                        if file == trace:
                            raise PermissionError
                        return unlink(file, **kwargs)

                    patch.setattr(Path, "unlink", blocked)
                else:

                    async def blocked_checkpoint(self, thread_id):
                        raise sqlite3.OperationalError

                    patch.setattr(AsyncSqliteSaver, "adelete_thread", blocked_checkpoint)
                assert (await c.post(path + "/delete")).status_code == 202
            error(await c.get(path), 404, "not_found")
            if failure == "unlink":
                assert (await c.post(path + "/delete")).status_code == 204
    async with servers(settings) as tools, api(settings, tools, scripted()) as c:
        assert (await c.get("/runs")).json() == []
        assert not trace.exists()
        with db.connect(settings.data_dir) as conn:
            assert not conn.execute("SELECT id FROM pending_deletions").fetchall()
        with closing(sqlite3.connect(settings.data_dir / "checkpoints.db")) as conn:
            assert not conn.execute(
                "SELECT 1 FROM checkpoints WHERE thread_id=?", (key,)
            ).fetchall()


async def test_historical_quality_and_pending_snapshot(settings: Settings):
    from hermes.api import Operator
    from hermes.graph.state import Analysis, Plan

    analysis = dict(
        summary="Historical conclusion",
        briefs=[],
        candidates=[],
        gaps=[],
        needs_more_research=False,
        actions=[],
    )
    plan = dict(in_scope=True, steps=[], topics=[], news_query=None)
    assert Plan.model_validate(plan).intent is None
    assert Analysis.model_validate(analysis).research_quality is None
    old: dict = dict(
        status="completed",
        plan=plan,
        analysis=analysis,
        artifact_path="old.md",
        notes=[dict(tool="search_web", source="researcher", kind="gap", claim="upstream")],
    )
    pending = dict(
        action_id="pending:0", tool_name="export_markdown", arguments={"body_markdown": "Frozen"}
    )
    session = runs.Session(
        None,
        [],
        [],
        {
            "old": old,
            "pending": dict(old, status="interrupted", pending=pending),
            "report": dict(
                old, notes=[], analysis=dict(analysis, findings=[{"text": "Historical finding"}])
            ),
        },
    )
    op = Operator(settings, session, None)
    assert op.snapshot("pending")["pending_interrupt"] == pending
    assert op.snapshot("report")["analysis"]["summary"] == "Historical conclusion"
    historical = op.snapshot("old")
    assert historical["research_quality"] == "insufficient_evidence"
    assert (
        historical["artifact_path"] == "old.md"
        and historical["analysis"]["summary"] != analysis["summary"]
    )
    assert old["analysis"]["summary"] == "Historical conclusion"
