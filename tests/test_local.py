import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import pytest
import pytest_asyncio

from hermes.config import load_settings
from hermes.domain import db
from hermes.domain.models import WatchAdd
from hermes.servers.local import create_server

pytestmark = pytest.mark.asyncio
type Call = Callable[..., Awaitable[dict]]

WATCH = {
    "source_run_id": "first",
    "action_id": "first:0",
    "asset_type": "crypto",
    "coin_id": "bitcoin",
    "symbol": "btc",
    "name": "Bitcoin",
    "thesis": "Rising volume",
    "risks": ["Volatility"],
    "entry_criteria": "Volume holds",
    "flip_if": "Volume falls",
    "confidence": "medium",
}
NOTE = {
    "source_run_id": "first",
    "action_id": "first:1",
    "title": "Note",
    "body_markdown": "A **note**.",
    "tags": ["crypto"],
}
BODY = """# Report

## Goal
Compare € prices.
## Summary
## Evidence
## Candidates
## Risks
## Actions taken
## Gaps
"""
EXPORT = {
    "source_run_id": "first",
    "action_id": "first:2",
    "title": "Report",
    "body_markdown": BODY,
}


@pytest_asyncio.fixture
async def call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Call]:
    monkeypatch.chdir(tmp_path)
    load_settings()
    from langchain.mcp import MCPAdapter

    async with MCPAdapter(create_server(tmp_path / "data")) as adapter:
        tools = {tool.name: tool for tool in await adapter.list_tools()}
        assert set(tools) == {"watchlist_list", "watchlist_add", "note_save", "export_markdown"}

        async def invoke(tool: str, **args: object) -> dict:
            result = await tools[tool].ainvoke(
                {"type": "tool_call", "name": tool, "id": "test", "args": args}
            )
            return result.artifact["structured_content"]

        yield invoke


def invalid(result: dict) -> None:
    assert not result["ok"] and result["error"]["code"] == "invalid_input"


async def test_upsert_conflict_and_historical_replay(call: Call, tmp_path: Path) -> None:
    first = await call("watchlist_add", **WATCH)
    original = first["data"]
    assert original["symbol"] == "BTC"
    updated = WATCH | {
        "source_run_id": "second",
        "action_id": "second:0",
        "name": "Different name",
        "thesis": "New thesis",
        "entry_criteria": "New entry",
        "risks": ["New risk"],
        "flip_if": "New exit",
        "confidence": "high",
    }
    current = (await call("watchlist_add", **updated))["data"]
    for field in ("id", "created_at", "name", "coin_id", "symbol"):
        assert current[field] == original[field]
    for field in ("thesis", "entry_criteria", "risks", "flip_if", "confidence", "source_run_id"):
        assert current[field] == updated[field]
    assert current["updated_at"] > original["updated_at"]

    conflict = WATCH | {"action_id": "first:3", "coin_id": "other"}
    refused = await call("watchlist_add", **conflict)
    assert refused["error"]["code"] == "ticker_conflict"
    assert all(text in refused["error"]["message"] for text in ("BTC", "bitcoin", "other"))
    assert await call("watchlist_add", **conflict) == refused
    invalid(await call("watchlist_add", **(WATCH | {"action_id": "first:3"})))
    assert await call("watchlist_add", **(WATCH | {"symbol": "BTC"})) == first
    invalid(await call("watchlist_add", **(WATCH | {"thesis": "changed"})))
    invalid(await call("note_save", **(NOTE | {"action_id": "first:0"})))
    assert (await call("watchlist_list"))["data"] == {"items": [current], "has_more": False}
    with db.connect(tmp_path / "data") as conn:
        assert conn.execute("SELECT count(*) FROM write_receipts").fetchone()[0] == 3
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


async def test_exact_keys_beyond_first_page(call: Call, tmp_path: Path) -> None:
    assert (await call("watchlist_list"))["data"] == {"items": [], "has_more": False}
    assert (await call("watchlist_add", **WATCH))["ok"]
    equity = WATCH | {"asset_type": "equity"}
    del equity["coin_id"]
    for index in range(1, 22):
        symbol = "BTC" if index == 1 else f"T{index}"
        args = equity | {"symbol": symbol, "action_id": f"page:{index}", "source_run_id": "page"}
        db.write(tmp_path / "data", WatchAdd.model_validate(args))
    page = (await call("watchlist_list"))["data"]
    assert page["has_more"] and len(page["items"]) == 20
    assert [item["symbol"] for item in page["items"]] == [f"T{i}" for i in range(21, 1, -1)]
    assert len((await call("watchlist_list", limit=0))["data"]["items"]) == 1
    keys = [{"asset_type": kind, "symbol": "btc"} for kind in ("crypto", "equity")]
    exact = (await call("watchlist_list", keys=keys, limit=1))["data"]
    assert not exact["has_more"]
    assert [row["coin_id"] for row in exact["items"]] == [None, "bitcoin"]
    for bad in ([], keys + [keys[0] | {"symbol": "BTC"}], keys * 51):
        invalid(await call("watchlist_list", keys=bad))


async def test_notes_concurrent_replay(call: Call, tmp_path: Path) -> None:
    first, second = await asyncio.gather(call("note_save", **NOTE), call("note_save", **NOTE))
    assert first["ok"] and first == second
    invalid(await call("note_save", **(NOTE | {"tags": []})))
    with db.connect(tmp_path / "data") as conn:
        (row,) = conn.execute("SELECT * FROM notes")
        assert row["id"] == first["data"]["id"]
        assert row["idempotency_key"] == NOTE["action_id"]
        assert json.loads(row["tags_json"]) == NOTE["tags"]


async def test_receipt_failure_rolls_back_both_writes(call: Call, tmp_path: Path) -> None:
    with db.connect(tmp_path / "data") as conn:
        conn.execute("""CREATE TRIGGER fail_receipt BEFORE INSERT ON write_receipts
                        BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
    for name, args in (("watchlist_add", WATCH), ("note_save", NOTE)):
        assert (await call(name, **args))["error"]["code"] == "upstream"
    with db.connect(tmp_path / "data") as conn:
        for table in ("notes", "watchlist_items", "write_receipts"):
            assert not conn.execute(f"SELECT * FROM {table}").fetchall()
        conn.execute("DROP TRIGGER fail_receipt")
    assert (await call("watchlist_add", **WATCH))["ok"]
    assert (await call("note_save", **NOTE))["ok"]


async def test_invalid_inputs_have_no_effect(call: Call, tmp_path: Path) -> None:
    for change in (
        {"action_id": "other:0"},
        {"action_id": "first:-1"},
        {"action_id": "first:01"},
        {"coin_id": None},
        {"coin_id": "BAD"},
        {"asset_type": "equity"},
        {"name": ""},
        {"symbol": "A" * 21},
        {"risks": []},
        {"risks": ["x"] * 9},
        {"risks": [""]},
        {"confidence": "very"},
        {"flip_if": "x" * 301},
        {"thesis": "x" * 2001},
    ):
        invalid(await call("watchlist_add", **(WATCH | change)))
    for change in (
        {"title": ""},
        {"tags": ["x"] * 9},
        {"tags": ["x" * 81]},
        {"body_markdown": "x" * 50_001},
    ):
        invalid(await call("note_save", **(NOTE | change)))
    with db.connect(tmp_path / "data") as conn:
        assert not conn.execute("SELECT * FROM write_receipts").fetchall()


async def test_export_confinement_and_headings(call: Call, tmp_path: Path) -> None:
    for run in ("../outside", r"..\outside", "a/b", "x" * 81, ""):
        args = EXPORT | {"source_run_id": run, "action_id": f"{run}:0"}
        invalid(await call("export_markdown", **args))
    for change in (
        {"path": str(tmp_path / "outside.md")},
        {"title": "Other"},
        {"body_markdown": BODY.replace("## Goal", "## Goals")},
        {"body_markdown": BODY.replace("## Risks\n## Actions taken", "## Actions taken\n## Risks")},
    ):
        invalid(await call("export_markdown", **(EXPORT | change)))
    assert not list(tmp_path.rglob("*.md"))


async def test_export_atomic_replay(call: Call, tmp_path: Path) -> None:
    path = tmp_path / "data" / "exports" / "first.md"
    other = EXPORT | {"body_markdown": BODY + "Other\n"}
    results = await asyncio.gather(
        call("export_markdown", **EXPORT), call("export_markdown", **other)
    )
    assert sum(result["ok"] for result in results) == 1
    winner = 0 if results[0]["ok"] else 1
    invalid(results[1 - winner])
    request = (EXPORT, other)[winner]
    assert results[winner] == {"ok": True, "data": {"path": str(path)}}
    before = path.stat().st_mtime_ns
    assert await call("export_markdown", **request) == results[winner]
    assert path.stat().st_mtime_ns == before
    assert path.read_bytes() == request["body_markdown"].encode()
    assert list(path.parent.iterdir()) == [path]
