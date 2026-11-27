"""
AGENT 4 · EXECUTOR
Arithmetic + one button. Never places an order.
"""

from __future__ import annotations
import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

import bus
import config
import db as dbmod
import fields
import links
from fees import fee_for_side

log = logging.getLogger("executor")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _dex_price(client: httpx.AsyncClient, mint: str) -> tuple[float | None, float | None]:
    try:
        r = await client.get(f"https://api.dexscreener.com/tokens/v1/solana/{mint}", timeout=10)
        r.raise_for_status()
        pair = fields.dex_pair(r.json())
        if not pair:
            return None, None
        return fields.dex_price_usd(pair), fields.dex_liquidity_usd(pair)
    except Exception:
        return None, None


async def size_and_push(verdict: dict, database, notifier) -> dict:
    mint = verdict["mint"]
    name = verdict.get("name") or mint[:8]
    score = verdict.get("score", 0)
    mode = config.mode()
    stack_pct = config.get_float("executor.stack_pct")
    max_pool_pct = config.get_float("executor.max_pool_pct")
    min_ticket = config.get_float("executor.min_ticket_usd")
    below_min = config.get("executor.below_min", "bump")

    # free stack
    bal = await dbmod.get_balance(database)
    if bal <= 0 and mode == "PAPER":
        bal = config.get_float("desk.paper_start_stack")
        await dbmod.write_balance(database, bal)
    open_pos = await dbmod.get_open_positions(database)
    in_use = sum(p["size_usd"] for p in open_pos)
    free = max(0.0, bal - in_use)

    size = bal * (stack_pct / 100.0)
    liq = verdict.get("liquidityUsd") or 0
    if liq > 0:
        size = min(size, liq * (max_pool_pct / 100.0))

    if size < min_ticket:
        if below_min == "bump" and free >= min_ticket:
            size = min_ticket
        else:
            return {
                "agent": "executor", "mint": mint, "signalPrice": None, "sizeUsd": size,
                "stackPct": stack_pct, "link": links.coin_url(mint), "mode": mode,
                "status": "skipped", "reason": "under $47.50" if below_min == "skip" else "no free stack",
            }

    if size > free:
        return {
            "agent": "executor", "mint": mint, "signalPrice": None, "sizeUsd": size,
            "stackPct": stack_pct, "link": links.coin_url(mint), "mode": mode,
            "status": "skipped", "reason": "no free stack",
        }

    size = round(size, 2)

    # re-check
    async with httpx.AsyncClient() as client:
        price, cur_liq = await _dex_price(client, mint)
        if price is None:
            return {
                "agent": "executor", "mint": mint, "signalPrice": None, "sizeUsd": size,
                "stackPct": stack_pct, "link": links.coin_url(mint), "mode": mode,
                "status": "skipped", "reason": "no price",
            }
        scan_liq = verdict.get("liquidityUsd") or cur_liq or 0
        if cur_liq and scan_liq and cur_liq < scan_liq * (1 - config.get_float("executor.recheck_liq_drop_pct") / 100):
            return {
                "agent": "executor", "mint": mint, "signalPrice": price, "sizeUsd": size,
                "stackPct": stack_pct, "link": links.coin_url(mint), "mode": mode,
                "status": "skipped", "reason": "liquidity dropping",
            }
        # price-up check vs analyst price if available
        analyst_price = verdict.get("priceUsd")
        if analyst_price and price > analyst_price * (1 + config.get_float("executor.recheck_price_up_pct") / 100):
            return {
                "agent": "executor", "mint": mint, "signalPrice": price, "sizeUsd": size,
                "stackPct": stack_pct, "link": links.coin_url(mint), "mode": mode,
                "status": "skipped", "reason": "ran before the push",
            }

    link = links.coin_url(mint, "solana")
    stop = config.get_float("risk.stop_pct")
    trail = config.get_float("risk.trail_pct")
    prefix = "PAPER · " if mode == "PAPER" else ""
    text = (
        f"{prefix}Buy {name} · ${size:.2f} · {stack_pct:.0f}% of stack\n"
        f"Auditor 8/8 · Analyst {score} · stop -{stop:.0f}% · trail {trail:.0f}%"
    )
    buttons = [
        [{"text": "Buy on FOMO", "url": link}],
        [{"text": "Bought", "callback_data": f"bought:{mint}"}, {"text": "Skip", "callback_data": f"skip:{mint}"}],
    ]
    await notifier.send(text, buttons=buttons)

    ts = _now_iso()
    await database.execute(
        "INSERT INTO signals(mint, ts, price, size_usd, stack_pct, link, mode, status) VALUES(?,?,?,?,?,?,?,?)",
        (mint, ts, price, size, stack_pct, link, mode, "sent"),
    )
    await database.commit()

    status = "sent"
    if mode == "PAPER":
        # fill immediately
        status = "bought"
        stop_price = price * (1 - stop / 100)
        await database.execute(
            "INSERT INTO positions(mint, opened_at, entry_price, size_usd, peak_price, stop_price, trail_active, mode, stop_pct) "
            "VALUES(?,?,?,?,?,?,0,?,?)",
            (mint, ts, price, size, price, stop_price, mode, stop),
        )
        await database.execute("UPDATE signals SET status='bought' WHERE mint=? AND ts=?", (mint, ts))
        await database.commit()
        await dbmod.add_activity(
            database, "bought", mint, "executor",
            f"Bought {name}", f"Executor · {ts[11:16]}", f"${size:.2f} · {stack_pct:.0f}% of stack",
        )
        # hand to risk via bus
        await bus.put_executor({"mint": mint, "entry_price": price, "size_usd": size, "mode": mode})

    return {
        "agent": "executor",
        "mint": mint,
        "signalPrice": price,
        "sizeUsd": size,
        "stackPct": stack_pct,
        "link": link,
        "mode": mode,
        "status": status,
        "reason": None,
        "name": name,
    }


async def run(database, notifier) -> None:
    log.info("Executor starting")
    while not bus.shutdown_event.is_set():
        if "executor" in config.PAUSED:
            await asyncio.sleep(5)
            continue
        try:
            verdict = await asyncio.wait_for(bus.get_analyst(), timeout=5)
            # skip if already skipped tonight
            row = await database.fetchone("SELECT mint FROM skips WHERE mint=?", (verdict["mint"],))
            if row:
                continue
            result = await size_and_push(verdict, database, notifier)
            log.info("executor %s status=%s size=%s", result["mint"][:8], result["status"], result.get("sizeUsd"))
            await dbmod.heartbeat(database, "executor")
        except asyncio.TimeoutError:
            await dbmod.heartbeat(database, "executor")
        except Exception as e:
            log.exception("executor error: %s", e)
            await asyncio.sleep(2)
