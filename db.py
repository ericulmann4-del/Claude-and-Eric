"""
SQLite schema (STEP 4) + helpers. WAL mode.
Uses stdlib sqlite3 + asyncio.to_thread (no aiosqlite dependency).
"""

from __future__ import annotations
import asyncio
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional, List

DB_PATH = Path(__file__).parent / "desk.db"

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS coins (
    mint TEXT PRIMARY KEY,
    name TEXT,
    symbol TEXT,
    pool TEXT,
    migrated_at TEXT,
    creator TEXT,
    creator_balance_at_migration REAL,
    holders INTEGER
);

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mint TEXT,
    ts TEXT,
    liquidity_usd REAL,
    top10_pct REAL,
    h1_change_pct REAL,
    age_min INTEGER,
    verdict TEXT,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mint TEXT,
    ts TEXT,
    layer INTEGER,
    name TEXT,
    value_text TEXT,
    pass INTEGER,
    source TEXT
);

CREATE TABLE IF NOT EXISTS verdicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mint TEXT,
    ts TEXT,
    alive_6h REAL,
    organic REAL,
    flush REAL,
    chase REAL,
    score INTEGER,
    pass INTEGER,
    reason TEXT,
    input_tokens INTEGER
);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mint TEXT,
    ts TEXT,
    price REAL,
    size_usd REAL,
    stack_pct REAL,
    link TEXT,
    mode TEXT,
    status TEXT
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mint TEXT,
    opened_at TEXT,
    entry_price REAL,
    size_usd REAL,
    peak_price REAL,
    stop_price REAL,
    trail_active INTEGER DEFAULT 0,
    closed_at TEXT,
    exit_price REAL,
    exit_reason TEXT,
    pnl_usd REAL,
    fees_usd REAL,
    mode TEXT,
    stop_pct REAL
);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    kind TEXT,
    mint TEXT,
    agent TEXT,
    title TEXT,
    subtitle TEXT,
    value TEXT
);

CREATE TABLE IF NOT EXISTS prices (
    mint TEXT,
    ts TEXT,
    price REAL,
    volume_m5 REAL
);
CREATE INDEX IF NOT EXISTS idx_prices_mint_ts ON prices(mint, ts);

CREATE TABLE IF NOT EXISTS balance (
    ts TEXT PRIMARY KEY,
    value REAL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    key TEXT,
    old TEXT,
    new TEXT,
    who TEXT
);

CREATE TABLE IF NOT EXISTS skips (
    mint TEXT PRIMARY KEY,
    until TEXT
);

CREATE TABLE IF NOT EXISTS heartbeats (
    agent TEXT PRIMARY KEY,
    ts TEXT
);

CREATE TABLE IF NOT EXISTS push_subs (
    endpoint TEXT PRIMARY KEY,
    p256dh TEXT,
    auth TEXT,
    created_at TEXT
);
"""


class DB:
    def __init__(self, path: Path = DB_PATH):
        self.path = path
        self._conn: Optional[sqlite3.Connection] = None

    def _connect_sync(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.commit()
        return conn

    async def connect(self) -> "DB":
        self._conn = await asyncio.to_thread(self._connect_sync)
        return self

    @property
    def conn(self) -> sqlite3.Connection:
        assert self._conn is not None
        return self._conn

    async def execute(self, sql: str, params: tuple = ()) -> None:
        def _run():
            try:
                self.conn.execute(sql, params)
                self.conn.commit()
            except sqlite3.OperationalError as e:
                if "no transaction" in str(e).lower() or "within a transaction" in str(e).lower():
                    self.conn.rollback()
                    self.conn.execute(sql, params)
                    self.conn.commit()
                else:
                    raise
        await asyncio.to_thread(_run)

    async def commit(self) -> None:
        """No-op: execute() already commits. Kept for agent compatibility."""
        pass

    async def fetchone(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        def _run():
            cur = self.conn.execute(sql, params)
            return cur.fetchone()
        return await asyncio.to_thread(_run)

    async def fetchall(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        def _run():
            cur = self.conn.execute(sql, params)
            return cur.fetchall()
        return await asyncio.to_thread(_run)

    # Support: async with db.execute("SELECT...", (...)) as cur:
    def execute_select(self, sql: str, params: tuple = ()):
        return _SelectCtx(self, sql, params)


class _SelectCtx:
    def __init__(self, db: DB, sql: str, params: tuple):
        self.db = db
        self.sql = sql
        self.params = params

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def fetchone(self):
        return await self.db.fetchone(self.sql, self.params)

    async def fetchall(self):
        return await self.db.fetchall(self.sql, self.params)


async def connect() -> DB:
    db = DB()
    await db.connect()
    return db


async def heartbeat(db: DB, agent: str) -> None:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    await db.execute(
        "INSERT INTO heartbeats(agent, ts) VALUES(?, ?) ON CONFLICT(agent) DO UPDATE SET ts=excluded.ts",
        (agent, ts),
    )


async def set_setting(db: DB, key: str, value: Any, who: str = "system") -> None:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    row = await db.fetchone("SELECT value FROM settings WHERE key=?", (key,))
    old = row["value"] if row else None
    await db.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, str(value), ts),
    )
    await db.execute(
        "INSERT INTO change_log(ts, key, old, new, who) VALUES(?,?,?,?,?)",
        (ts, key, str(old) if old is not None else None, str(value), who),
    )


async def load_settings(db: DB) -> list:
    rows = await db.fetchall("SELECT key, value FROM settings")
    return [(r["key"], r["value"]) for r in rows]


async def add_activity(db: DB, kind: str, mint: str, agent: str, title: str, subtitle: str, value: str) -> None:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    await db.execute(
        "INSERT INTO activity(ts, kind, mint, agent, title, subtitle, value) VALUES(?,?,?,?,?,?,?)",
        (ts, kind, mint, agent, title, subtitle, value),
    )


async def write_price(db: DB, mint: str, price: float, volume_m5: float | None = None) -> None:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    await db.execute(
        "INSERT INTO prices(mint, ts, price, volume_m5) VALUES(?,?,?,?)",
        (mint, ts, price, volume_m5),
    )


async def write_balance(db: DB, value: float) -> None:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    await db.execute(
        "INSERT INTO balance(ts, value) VALUES(?,?) ON CONFLICT(ts) DO UPDATE SET value=excluded.value",
        (ts, value),
    )


async def get_open_positions(db: DB) -> list:
    rows = await db.fetchall("SELECT * FROM positions WHERE closed_at IS NULL ORDER BY opened_at")
    return [dict(r) for r in rows]


async def get_balance(db: DB) -> float:
    row = await db.fetchone("SELECT value FROM balance ORDER BY ts DESC LIMIT 1")
    return float(row["value"]) if row else 0.0
