import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from hermes.domain.models import NoteSave, WatchAdd, WatchList, error

SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist_items (
  id INTEGER PRIMARY KEY,
  asset_type TEXT NOT NULL CHECK (asset_type IN ('crypto', 'equity')),
  symbol TEXT NOT NULL,
  name TEXT NOT NULL,
  thesis TEXT NOT NULL,
  risks_json TEXT NOT NULL,
  entry_criteria TEXT NOT NULL,
  flip_if TEXT NOT NULL,
  coin_id TEXT,
  confidence TEXT NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
  source_run_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (asset_type, symbol)
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  body_markdown TEXT NOT NULL,
  tags_json TEXT NOT NULL,
  source_run_id TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS write_receipts (
  action_id TEXT PRIMARY KEY,
  request_json TEXT NOT NULL,
  result_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_deletions (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deleted_runs (id TEXT PRIMARY KEY COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  goal TEXT NOT NULL,
  status TEXT NOT NULL CHECK (
    status IN ('running', 'interrupted', 'completed', 'failed', 'cancelled')
  ),
  artifact_path TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
"""


@contextmanager
def connect(data_dir: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(data_dir / "hermes.db")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db


def initialize(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    with connect(data_dir) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)


def _item(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["risks"] = json.loads(item.pop("risks_json"))
    return item


def watchlist_page(data_dir: Path, query: str, kind: str, offset: int, limit: int) -> dict:
    with connect(data_dir) as db:
        rows = db.execute(
            """SELECT * FROM watchlist_items
               WHERE (? = '' OR asset_type = ?)
                 AND (instr(lower(name), lower(?)) OR instr(lower(symbol), lower(?))
                      OR instr(lower(coalesce(coin_id,'')), lower(?)))
               ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?""",
            (kind, kind, query, query, query, limit + 1, offset),
        ).fetchall()
    return {"items": [_item(row) for row in rows[:limit]], "has_more": len(rows) > limit}


def watchlist_list(data_dir: Path, query: WatchList) -> dict:
    limit = min(100, max(1, query.limit))
    sql = "SELECT * FROM watchlist_items"
    params: list[str | int] = []
    if query.keys:
        pairs = ",".join("(?, ?)" for _ in query.keys)
        sql += f" WHERE (asset_type, symbol) IN (VALUES {pairs})"
        for key in query.keys:
            params.extend((key.asset_type, key.symbol))
    sql += " ORDER BY updated_at DESC, id DESC"
    if not query.keys:
        sql += " LIMIT ?"
        params.append(limit + 1)
    with connect(data_dir) as db:
        rows = db.execute(sql, params).fetchall()
    more = not query.keys and len(rows) > limit
    items = [_item(row) for row in (rows[:limit] if more else rows)]
    return {"ok": True, "data": {"items": items, "has_more": more}}


def _upsert(db: sqlite3.Connection, watch: WatchAdd, now: str) -> dict:
    row = db.execute(
        """
        INSERT INTO watchlist_items (
            asset_type, symbol, name, thesis, risks_json, entry_criteria, flip_if,
            coin_id, confidence, source_run_id, created_at, updated_at
        ) VALUES (
            :asset_type, :symbol, :name, :thesis, :risks_json, :entry_criteria, :flip_if,
            :coin_id, :confidence, :source_run_id, :now, :now
        )
        ON CONFLICT(asset_type, symbol) DO UPDATE SET
            thesis=excluded.thesis, risks_json=excluded.risks_json,
            entry_criteria=excluded.entry_criteria, flip_if=excluded.flip_if,
            confidence=excluded.confidence, source_run_id=excluded.source_run_id,
            updated_at=excluded.updated_at
        WHERE watchlist_items.coin_id IS excluded.coin_id
        RETURNING *
        """,
        watch.model_dump() | {"risks_json": json.dumps(watch.risks), "now": now},
    ).fetchone()
    if row is None:
        existing = db.execute(
            "SELECT coin_id FROM watchlist_items WHERE asset_type=? AND symbol=?",
            (watch.asset_type, watch.symbol),
        ).fetchone()
        return error(
            "ticker_conflict",
            f"{watch.symbol} already tracks {existing['coin_id']}, not {watch.coin_id}",
        )
    return {"ok": True, "data": _item(row)}


def write(data_dir: Path, action: WatchAdd | NoteSave) -> dict:
    tool = "watchlist_add" if isinstance(action, WatchAdd) else "note_save"
    request = json.dumps({"tool": tool, "arguments": action.model_dump()}, sort_keys=True)
    with connect(data_dir) as db:
        db.execute("BEGIN IMMEDIATE")
        receipt = db.execute(
            "SELECT * FROM write_receipts WHERE action_id=?", (action.action_id,)
        ).fetchone()
        if receipt:
            if receipt["request_json"] != request:
                return error("invalid_input", "action_id already used for a different request")
            return json.loads(receipt["result_json"])

        now = datetime.now(UTC).isoformat(timespec="microseconds")
        if isinstance(action, WatchAdd):
            result = _upsert(db, action, now)
        else:
            cursor = db.execute(
                """INSERT INTO notes (
                    title, body_markdown, tags_json, source_run_id, idempotency_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    action.title,
                    action.body_markdown,
                    json.dumps(action.tags),
                    action.source_run_id,
                    action.action_id,
                    now,
                ),
            )
            result = {"ok": True, "data": {"id": cursor.lastrowid}}
        db.execute(
            "INSERT INTO write_receipts VALUES (?, ?, ?)",
            (action.action_id, request, json.dumps(result)),
        )
        return result
