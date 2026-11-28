"""
AGENT 5 · RISK
Decides exits and sends the Sell button. Never places an order.
"""

from __future__ import annotations
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Any

import httpx

import bus
import config
import db as dbmod
import fields
import links
from fees import round_trip_fees

log = logging.getLogger("risk")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


async def _dex_batch(client: httpx.AsyncClient, mints: list[str]) -> dict[str, dict]:
    if not mints:
        return {}
    try:
        r = await client.get(f"https://api.dexscreener.com/tokens/v1/solana/{','.join(mints)}", timeout=12)
        r.raise_for_status()
        data = r.json()
        out = {}
        if isinstance(data, list):
            for p in data:
                m = fields.dex_mint(p)
                if m:
                    out[m] = p
        return out
    except Exception as e:
        log.warning("risk dex batch: %s", e)
        return {}


async def poll_positions(database, notifier) -> None:
    positions = await dbmod.get_open_positions(database)
    if not positions:
        return
    mints = [p["mint"] for p in positions]
    async with httpx.AsyncClient() as client:
        pairs = await _dex_batch(client, mints)

    stop_pct_setting = config.get_float("risk.stop_pct")
    trail_start = config.get_float("risk.trail_start_pct")
    trail_pct = config.get_float("risk.trail_pct")
    timeout_h = config.get_float("risk.timeout_h")
    min_gain = config.get_float("risk.timeout_min_gain_pct")

    for pos in positions:
        mint = pos["mint"]
        if pos.get("exit_reason"):
            # LIVE exit already alerted; waiting for the owner to press "Sold"
            continue
        pair = pairs.get(mint)
        if not pair:
            continue
        price = fields.dex_price_usd(pair)
        vol = fields.dex_volume_m5(pair)
        if price is None:
            continue
        await dbmod.write_price(database, mint, price, vol)

        entry = pos["entry_price"]
        peak = max(pos["peak_price"] or entry, price)
        stop_price = pos["stop_price"]
        trail_active = bool(pos["trail_active"])
        opened = _parse_ts(pos["opened_at"])
        age_h = (datetime.now(timezone.utc) - opened).total_seconds() / 3600
        # this position's stop (never loosen)
        pos_stop_pct = pos.get("stop_pct") or stop_pct_setting

        # update peak
        await database.execute("UPDATE positions SET peak_price=? WHERE id=?", (peak, pos["id"]))

        reason = None
        # stop
        if price <= entry * (1 - pos_stop_pct / 100):
            reason = "stop"
        # trail arm
        if not trail_active and price >= entry * (1 + trail_start / 100):
            trail_active = True
            await database.execute("UPDATE positions SET trail_active=1 WHERE id=?", (pos["id"],))
        # trail exit
        if trail_active and price <= peak * (1 - trail_pct / 100):
            reason = "trail"
        # timeout
        if reason is None and age_h >= timeout_h and price < entry * (1 + min_gain / 100):
            reason = "timeout"
        # liquidity 0
        liq = fields.dex_liquidity_usd(pair) or 0
        if reason is None and liq <= 0:
            reason = "pulled"

        await database.commit()

        if not reason:
            continue

        # EXIT
        name = mint[:8]
        row = await database.fetchone("SELECT name, symbol FROM coins WHERE mint=?", (mint,))
        if row:
            name = row["name"] or row["symbol"] or name

        pnl = (price - entry) / entry * pos["size_usd"]
        fees = round_trip_fees(pos["size_usd"])
        pnl_net = pnl - fees
        pct = (price - entry) / entry * 100
        link = links.coin_url(mint)
        mode = pos["mode"]
        ts = _now_iso()

        if mode == "PAPER":
            status = "closed"
            await database.execute(
                "UPDATE positions SET closed_at=?, exit_price=?, exit_reason=?, pnl_usd=?, fees_usd=? WHERE id=?",
                (ts, price, reason, pnl_net, fees, pos["id"]),
            )
            # update balance
            bal = await dbmod.get_balance(database)
            await dbmod.write_balance(database, bal + pnl_net)
        else:
            status = "exiting"
            await database.execute(
                "UPDATE positions SET exit_price=?, exit_reason=?, pnl_usd=?, fees_usd=? WHERE id=?",
                (price, reason, pnl_net, fees, pos["id"]),
            )
        await database.commit()

        if reason == "trail":
            text = f"{'PAPER · ' if mode=='PAPER' else ''}Sold {name} · +${pnl_net:.2f} (+{pct:.1f}%)"
            act_kind = "sold"
            subtitle = "Risk · trailing stop"
            value = f"+${pnl_net:.2f} · +{pct:.1f}%"
        elif reason == "stop":
            text = f"{'PAPER · ' if mode=='PAPER' else ''}{name} hit the -{pos_stop_pct:.0f}% stop · -${abs(pnl_net):.2f}"
            act_kind = "stopped"
            subtitle = f"Risk · -{pos_stop_pct:.0f}% stop"
            value = f"-${abs(pnl_net):.2f}"
        else:
            text = f"{'PAPER · ' if mode=='PAPER' else ''}Sell {name}, dead money · {pct:.1f}% in {timeout_h:.0f}h"
            act_kind = "sold"
            subtitle = "Risk · timeout"
            value = f"{pct:.1f}%"

        buttons = [
            [{"text": "Sell on FOMO", "url": link}],
            [{"text": "Sold", "callback_data": f"sold:{mint}"}],
        ]
        await notifier.send(text, buttons=buttons)
        await dbmod.add_activity(database, act_kind, mint, "risk", f"{act_kind.title()} {name}", subtitle, value)
        log.info("exit %s reason=%s pnl=%.2f", mint[:8], reason, pnl_net)


async def run(database, notifier) -> None:
    log.info("Risk starting")
    while not bus.shutdown_event.is_set():
        if "risk" in config.PAUSED:
            await asyncio.sleep(5)
            continue
        try:
            await poll_positions(database, notifier)
            await dbmod.heartbeat(database, "risk")
        except Exception as e:
            log.exception("risk error: %s", e)
        await asyncio.sleep(config.get_int("risk.poll_s"))
