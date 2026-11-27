"""
Plan B: JSON writer. Every 15s writes state.json, chart.json, activity.json, coin/{mint}.json
under the secret path /d/{DATA_PATH}/ (files only, no keys).
"""

from __future__ import annotations
import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import config
import db as dbmod
import links

log = logging.getLogger("api")

DATA_ROOT = Path(__file__).parent / "data" / config.DATA_PATH


async def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    tmp.replace(path)


async def build_state(database) -> dict:
    bal = await dbmod.get_balance(database)
    if bal <= 0:
        bal = config.get_float("desk.paper_start_stack")
    # today % and multiplier would need night-start balance – simplified
    mode = config.mode()
    agents = []
    for name in ("scanner", "auditor", "analyst", "executor", "risk"):
        row = await database.fetchone("SELECT ts FROM heartbeats WHERE agent=?", (name,))
        agents.append({
            "name": name,
            "status": "running" if row else "unknown",
            "last": row["ts"] if row else None,
        })
    return {
        "balance": round(bal, 2),
        "todayPct": 0.0,
        "multiplier": 1.0,
        "mode": mode,
        "agents": agents,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


async def build_activity(database, limit: int = 30) -> list:
    rows = await database.fetchall(
        "SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,)
    )
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "ts": r["ts"],
            "kind": r["kind"],
            "mint": r["mint"],
            "agent": r["agent"],
            "title": r["title"],
            "subtitle": r["subtitle"],
            "value": r["value"],
            "link": links.coin_url(r["mint"]) if r["mint"] else None,
        })
    return out


async def build_chart(database, range_: str = "LIVE") -> dict:
    rows = await database.fetchall(
        "SELECT ts, value FROM balance ORDER BY ts DESC LIMIT 500"
    )
    points = [{"t": r["ts"], "v": r["value"]} for r in reversed(rows)]
    return {"range": range_, "points": points}


async def writer_loop(database) -> None:
    log.info("JSON writer started → %s", DATA_ROOT)
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    while not __import__("bus").shutdown_event.is_set():
        try:
            state = await build_state(database)
            activity = await build_activity(database)
            chart = await build_chart(database)
            await write_json(DATA_ROOT / "state.json", state)
            await write_json(DATA_ROOT / "activity.json", activity)
            await write_json(DATA_ROOT / "chart.json", chart)
            # open positions coins
            positions = await dbmod.get_open_positions(database)
            for p in positions:
                mint = p["mint"]
                prices = await database.fetchall(
                    "SELECT ts, price, volume_m5 FROM prices WHERE mint=? ORDER BY ts DESC LIMIT 120", (mint,)
                )
                coin = {
                    "mint": mint,
                    "entry": p["entry_price"],
                    "size": p["size_usd"],
                    "peak": p["peak_price"],
                    "stop": p["stop_price"],
                    "trail_active": bool(p["trail_active"]),
                    "mode": p["mode"],
                    "link": links.coin_url(mint),
                    "candles": [{"t": r["ts"], "c": r["price"], "v": r["volume_m5"]} for r in reversed(prices)],
                }
                await write_json(DATA_ROOT / "coin" / f"{mint}.json", coin)
        except Exception as e:
            log.exception("writer error: %s", e)
        await asyncio.sleep(15)
