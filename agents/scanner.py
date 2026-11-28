"""
AGENT 1 · SCANNER
Counts and cuts. Every coin that graduates off the pumpfun curve and lands on PumpSwap.
"""

from __future__ import annotations
import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx
import websockets

import bus
import config
import db as dbmod
import fields

log = logging.getLogger("scanner")

PUMPPORTAL_WS = "wss://pumpportal.fun/api/data"
DEX_URL = "https://api.dexscreener.com/tokens/v1/solana"

# Waiting room: mint -> {migrated_at, creator, creator_balance, name, symbol, pool, first_seen}
waiting: dict[str, dict[str, Any]] = {}
passed_tonight: set[str] = set()
runners_today: dict[str, str] = {}  # normalized name/symbol -> mint


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(s: str | None) -> str:
    if not s:
        return ""
    return "".join(c for c in s.lower() if c.isalnum())


async def _dex_batch(client: httpx.AsyncClient, mints: list[str]) -> dict[str, dict]:
    """Return mint -> best pair."""
    if not mints:
        return {}
    # DexScreener allows comma-separated
    url = f"{DEX_URL}/{','.join(mints[:30])}"
    try:
        r = await client.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()
        by_mint: dict[str, list] = {}
        if isinstance(data, list):
            for pair in data:
                m = fields.dex_mint(pair)
                if m:
                    by_mint.setdefault(m, []).append(pair)
        # prefer the PumpSwap pair (that is the graduation pool), else highest liquidity
        return {m: fields.dex_pair(pairs) for m, pairs in by_mint.items()}
    except Exception as e:
        log.warning("dex batch error: %s", e)
        return {}


def _is_copycat(name: str | None, symbol: str | None) -> str | None:
    n = _norm(name)
    s = _norm(symbol)
    for key, other_mint in runners_today.items():
        if not key:
            continue
        if n and (n == key or n in key or key in n):
            return f"copycat of {key}"
        if s and (s == key or s in key or key in s):
            return f"copycat of {key}"
    return None


async def process_waiting_room(client: httpx.AsyncClient, database) -> None:
    if not waiting:
        return
    mints = list(waiting.keys())
    pairs = await _dex_batch(client, mints)
    min_liq = config.get_float("scanner.min_liquidity_usd")
    max_top10 = config.get_float("scanner.max_top10_pct")
    max_h1 = config.get_float("scanner.max_h1_change_pct")
    min_age = config.get_int("scanner.min_pool_age_min")
    max_wait = config.get_int("scanner.max_wait_min")
    runner_pct = config.get_float("scanner.runner_h24_pct")

    now = time.time()
    to_drop = []

    for mint, meta in list(waiting.items()):
        pair = pairs.get(mint)
        age_min = int((now - meta["first_seen"]) / 60)

        if age_min >= max_wait:
            to_drop.append(mint)
            decision = {
                "agent": "scanner",
                "mint": mint,
                "name": meta.get("name"),
                "symbol": meta.get("symbol"),
                "pool": meta.get("pool"),
                "liquidityUsd": None,
                "top10Pct": None,
                "h1ChangePct": None,
                "ageMin": age_min,
                "verdict": "kill",
                "reason": "never qualified",
                "ts": _now_iso(),
            }
            await _emit(database, decision)
            continue

        if not pair:
            # not on Dex yet – keep waiting
            continue

        # update name/symbol/pool from dex if missing
        meta["name"] = meta.get("name") or fields.dex_name(pair)
        meta["symbol"] = meta.get("symbol") or fields.dex_symbol(pair)
        # Always take the pool ADDRESS from DexScreener. PumpPortal's "pool" field is not
        # guaranteed to be an address (e.g. "pump-amm"); a wrong pool makes the Auditor's
        # liquidity layer return "no data" and lets the pool inflate the top-10 check.
        meta["pool"] = fields.dex_pool(pair) or meta.get("pool")

        liq = fields.dex_liquidity_usd(pair) or 0
        h1 = fields.dex_price_change_h1(pair) or 0
        price = fields.dex_price_usd(pair)
        vol_m5 = fields.dex_volume_m5(pair)
        if price is not None:
            await dbmod.write_price(database, mint, price, vol_m5)

        # track runners
        h24 = fields.dex_price_change_h24(pair) or 0
        if h24 >= runner_pct:
            runners_today[_norm(meta.get("name"))] = mint
            runners_today[_norm(meta.get("symbol"))] = mint

        # kill checks in order
        reason = None
        if liq < min_liq:
            reason = f"liq ${liq/1000:.1f}K"
        if reason is None:
            # top10 needs RugCheck or RPC – for scanner we approximate later; for now skip strict top10 if no data
            pass
        if reason is None and h1 > max_h1:
            reason = f"+{h1:.0f}% in 1h"
        if reason is None:
            cc = _is_copycat(meta.get("name"), meta.get("symbol"))
            if cc:
                reason = cc

        if reason:
            to_drop.append(mint)
            decision = {
                "agent": "scanner",
                "mint": mint,
                "name": meta.get("name"),
                "symbol": meta.get("symbol"),
                "pool": meta.get("pool"),
                "liquidityUsd": liq,
                "top10Pct": None,
                "h1ChangePct": h1,
                "ageMin": age_min,
                "verdict": "kill",
                "reason": reason,
                "ts": _now_iso(),
            }
            await _emit(database, decision)
            continue

        # pass condition
        if age_min >= min_age and mint not in passed_tonight:
            passed_tonight.add(mint)
            to_drop.append(mint)
            decision = {
                "agent": "scanner",
                "mint": mint,
                "name": meta.get("name"),
                "symbol": meta.get("symbol"),
                "pool": meta.get("pool"),
                "liquidityUsd": liq,
                "top10Pct": None,
                "h1ChangePct": h1,
                "ageMin": age_min,
                "verdict": "pass",
                "reason": None,
                "ts": _now_iso(),
            }
            await _emit(database, decision)
            # enrich coin row
            await database.execute(
                "INSERT INTO coins(mint, name, symbol, pool, migrated_at, creator, creator_balance_at_migration) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(mint) DO UPDATE SET "
                "name=excluded.name, symbol=excluded.symbol, pool=excluded.pool",
                (
                    mint,
                    meta.get("name"),
                    meta.get("symbol"),
                    meta.get("pool"),
                    meta.get("migrated_at"),
                    meta.get("creator"),
                    meta.get("creator_balance"),
                ),
            )
            await database.commit()
            await bus.put_scanner(decision)

    for m in to_drop:
        waiting.pop(m, None)


async def _emit(database, decision: dict) -> None:
    log.info(
        "%s %s %s liq=%s top10=%s h1=%s age=%s",
        decision["ts"],
        decision["mint"][:8],
        decision["verdict"],
        decision.get("liquidityUsd"),
        decision.get("top10Pct"),
        decision.get("h1ChangePct"),
        decision.get("ageMin"),
    )
    await database.execute(
        "INSERT INTO scans(mint, ts, liquidity_usd, top10_pct, h1_change_pct, age_min, verdict, reason) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            decision["mint"],
            decision["ts"],
            decision.get("liquidityUsd"),
            decision.get("top10Pct"),
            decision.get("h1ChangePct"),
            decision.get("ageMin"),
            decision["verdict"],
            decision.get("reason"),
        ),
    )
    await database.commit()


async def on_migration(msg: dict, database) -> None:
    mint = fields.pumpportal_mint(msg)
    if not mint or mint in waiting or mint in passed_tonight:
        return
    creator = fields.pumpportal_creator(msg)
    pool = fields.pumpportal_pool(msg)
    waiting[mint] = {
        "migrated_at": _now_iso(),
        "first_seen": time.time(),
        "creator": creator,
        "creator_balance": None,
        "name": None,
        "symbol": None,
        "pool": pool,
    }
    log.info("new migration %s creator=%s", mint[:8], (creator or "")[:8])


async def ws_loop(database) -> None:
    backoff = 1
    while not bus.shutdown_event.is_set():
        try:
            async with websockets.connect(PUMPPORTAL_WS, ping_interval=20) as ws:
                await ws.send(json.dumps({"method": "subscribeMigration"}))
                log.info("PumpPortal subscribed")
                backoff = 1
                last_msg = time.time()
                while not bus.shutdown_event.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=30)
                        last_msg = time.time()
                        msg = json.loads(raw)
                        # save one raw sample
                        try:
                            path = dbmod.DB_PATH.parent / "logs" / "raw" / "pumpportal_migration.json"
                            if not path.exists():
                                path.write_text(json.dumps(msg, indent=2))
                        except Exception:
                            pass
                        await on_migration(msg, database)
                    except asyncio.TimeoutError:
                        if time.time() - last_msg > 120:
                            log.warning("PumpPortal silent 120s – reconnect")
                            break
        except Exception as e:
            log.warning("PumpPortal ws error: %s – backoff %ss", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


async def poll_loop(database) -> None:
    async with httpx.AsyncClient() as client:
        while not bus.shutdown_event.is_set():
            if "scanner" in config.PAUSED:
                await asyncio.sleep(5)
                continue
            try:
                await process_waiting_room(client, database)
                await dbmod.heartbeat(database, "scanner")
            except Exception as e:
                log.exception("scanner poll error: %s", e)
            await asyncio.sleep(config.get_int("scanner.poll_s"))


async def run(database) -> None:
    log.info("Scanner starting")
    await asyncio.gather(ws_loop(database), poll_loop(database))
