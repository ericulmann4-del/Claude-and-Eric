"""
ONE always-on process: agents + Telegram long polling + JSON writer (Plan B).
"""

from __future__ import annotations
import asyncio
import logging
import sys
from pathlib import Path
from datetime import datetime, timezone

# ensure desk package root
sys.path.insert(0, str(Path(__file__).parent))

import config
import db as dbmod
import bus
from telegram import Notifier
from agents import scanner, auditor, analyst, executor, risk
import api

# logs/ is git-ignored, so it does not exist on a fresh VPS checkout
(Path(__file__).parent / "logs").mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(Path(__file__).parent / "logs" / "desk.log"),
    ],
)
# Never log full URLs that contain the Telegram bot token
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("main")

# LIVE gate: minimum PAPER history before real money
LIVE_MIN_PAPER_TRADES = 10
LIVE_MIN_PAPER_HOURS = 24


async def _live_price(mint: str) -> float | None:
    import httpx
    import fields
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(f"https://api.dexscreener.com/tokens/v1/solana/{mint}", timeout=10)
            r.raise_for_status()
            pair = fields.dex_pair(r.json())
            return fields.dex_price_usd(pair) if pair else None
    except Exception:
        return None


async def apply_setting(database, key: str, value, who: str = "telegram") -> tuple[bool, str]:
    """Validate + set in memory + save to DB so it survives a restart."""
    ok, msg = config.set_setting(key, value, who=who)
    if ok and key not in config.NOT_PERSISTED:
        await dbmod.set_setting(database, key, config.get(key), who)
    return ok, msg


async def handle_command(cmd: str, text: str, chat_id: int, database, notifier: Notifier) -> None:
    """Telegram commands (STEP 9)."""
    import re
    from datetime import datetime, timezone, timedelta
    import links

    low = text.lower().strip()
    raw = text.strip()

    # ----- callbacks -----
    if cmd.startswith("callback:bought:"):
        mint = cmd.split(":", 2)[2]
        if await database.fetchone("SELECT id FROM positions WHERE mint=? AND closed_at IS NULL", (mint,)):
            await notifier.send(f"{mint[:8]}… is already on the desk.")
            return
        sig = await database.fetchone(
            "SELECT * FROM signals WHERE mint=? AND status='sent' ORDER BY ts DESC LIMIT 1", (mint,)
        )
        if not sig:
            await notifier.send(f"No open signal for {mint[:8]}…")
            return
        price = await _live_price(mint) or sig["price"]
        stop = config.get_float("risk.stop_pct")
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        await database.execute(
            "INSERT INTO positions(mint, opened_at, entry_price, size_usd, peak_price, stop_price, trail_active, mode, stop_pct) "
            "VALUES(?,?,?,?,?,?,0,?,?)",
            (mint, ts, price, sig["size_usd"], price, price * (1 - stop / 100), sig["mode"], stop),
        )
        await database.execute("UPDATE signals SET status='bought' WHERE id=?", (sig["id"],))
        await notifier.send(
            f"Tracking {mint[:8]}… · ${sig['size_usd']:.2f} @ {price:.6g}\n"
            f"Risk watches it now (stop -{stop:g}%)."
        )
        return
    if cmd.startswith("callback:skip:"):
        mint = cmd.split(":", 2)[2]
        until = (datetime.now(timezone.utc) + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        await database.execute("INSERT OR REPLACE INTO skips(mint, until) VALUES(?,?)", (mint, until))
        await notifier.send(f"Skipped {mint[:8]}… for the night")
        return
    if cmd.startswith("callback:sold:"):
        mint = cmd.split(":", 2)[2]
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        await database.execute(
            "UPDATE positions SET closed_at=? WHERE mint=? AND closed_at IS NULL",
            (ts, mint),
        )
        await notifier.send(f"Closed {mint[:8]}…")
        return

    # ----- simple commands -----
    if low in ("status", "/status"):
        bal = await dbmod.get_balance(database)
        mode = config.mode()
        pos = await dbmod.get_open_positions(database)
        lines = [f"Mode: {mode}", f"Balance: ${bal:.2f}", f"Open: {len(pos)}"]
        for p in pos:
            url = links.coin_url(p["mint"])
            lines.append(f"  {p['mint'][:8]}… ${p['size_usd']:.2f} @ {p['entry_price']}\n  {url}")
        await notifier.send("\n".join(lines))
        return

    if low in ("paper", "/paper"):
        ok, msg = await apply_setting(database, "desk.mode", "PAPER")
        await notifier.send(msg)
        return

    if raw != "LIVE" and low in ("live", "/live"):
        await notifier.send("Type LIVE (all caps) to confirm switch to LIVE mode.")
        return

    if raw == "LIVE":
        # Safety: require at least one full PAPER night (closed positions or activity spanning a report cycle)
        paper_trades = await database.fetchone(
            "SELECT COUNT(*) AS n FROM positions WHERE mode='PAPER' AND closed_at IS NOT NULL"
        )
        paper_scans = await database.fetchone(
            "SELECT COUNT(*) AS n FROM scans WHERE ts >= datetime('now', '-20 hours')"
        )
        n_trades = paper_trades["n"] if paper_trades else 0
        n_scans = paper_scans["n"] if paper_scans else 0
        span = await database.fetchone(
            "SELECT (julianday(MAX(ts)) - julianday(MIN(ts))) * 24 AS h FROM scans"
        )
        hours = (span["h"] or 0) if span else 0
        need_trades, need_hours = LIVE_MIN_PAPER_TRADES, LIVE_MIN_PAPER_HOURS
        if n_trades < need_trades or hours < need_hours:
            await notifier.send(
                "LIVE blocked.\n"
                f"PAPER track record: {n_trades}/{need_trades} closed trades, "
                f"{hours:.0f}/{need_hours}h of scanning.\n"
                "Stay in PAPER until both are reached."
            )
            return
        ok, msg = await apply_setting(database, "desk.mode", "LIVE")
        await notifier.send(f"{msg}\nPAPER night check passed ({n_trades} closed PAPER trades).")
        return

    if low in ("invite", "/invite"):
        await notifier.send(f"Invite: {links.SIGNUP_URL}")
        return

    if low in ("report", "/report"):
        import report as reportmod
        await reportmod.send_report(database, notifier)
        return

    if low in ("metrics", "/metrics", "stats", "/stats"):
        # Agent performance metrics
        lines = ["Agent metrics (all time)"]

        # Scanner
        sc = await database.fetchone(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN verdict='kill' THEN 1 ELSE 0 END) AS kills, "
            "SUM(CASE WHEN verdict='pass' THEN 1 ELSE 0 END) AS passes "
            "FROM scans"
        )
        if sc and sc["total"]:
            lines.append(f"Scanner: {sc['total']} seen · {sc['kills'] or 0} killed · {sc['passes'] or 0} passed")
        else:
            lines.append("Scanner: no data yet")

        # Auditor
        au = await database.fetchone(
            "SELECT COUNT(DISTINCT mint) AS coins, "
            "SUM(CASE WHEN pass=0 THEN 1 ELSE 0 END) AS reds "
            "FROM audits"
        )
        if au and au["coins"]:
            lines.append(f"Auditor: {au['coins']} coins · {au['reds'] or 0} red layers")
        else:
            lines.append("Auditor: no data yet")

        # Analyst
        an = await database.fetchone(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN pass=1 THEN 1 ELSE 0 END) AS passed, "
            "COALESCE(AVG(score),0) AS avg_score, "
            "COALESCE(SUM(input_tokens),0) AS tokens "
            "FROM verdicts"
        )
        if an and an["total"]:
            lines.append(f"Analyst: {an['total']} scored · {an['passed'] or 0} passed · avg {an['avg_score']:.0f} · {an['tokens']:,} tokens")
        else:
            lines.append("Analyst: no data yet")

        # Executor
        ex = await database.fetchone(
            "SELECT COUNT(*) AS signals, "
            "SUM(CASE WHEN status='bought' THEN 1 ELSE 0 END) AS buys "
            "FROM signals"
        )
        if ex and ex["signals"]:
            lines.append(f"Executor: {ex['signals']} signals · {ex['buys'] or 0} bought")
        else:
            lines.append("Executor: no data yet")

        # Risk / PnL
        rk = await database.fetchone(
            "SELECT COUNT(*) AS closed, "
            "COALESCE(SUM(pnl_usd),0) AS pnl, "
            "SUM(CASE WHEN pnl_usd>=0 THEN 1 ELSE 0 END) AS wins "
            "FROM positions WHERE closed_at IS NOT NULL"
        )
        if rk and rk["closed"]:
            wr = (rk["wins"] or 0) / rk["closed"] * 100
            lines.append(f"Risk: {rk['closed']} closed · {wr:.0f}% win · PnL ${rk['pnl']:.2f}")
        else:
            lines.append("Risk: no closed trades yet")

        await notifier.send("\n".join(lines))
        return

    if low.startswith("set stop"):
        m = re.search(r"([\d.]+)", low)
        if m:
            val = float(m.group(1))
            ok, msg = await apply_setting(database, "risk.stop_pct", val)
            await notifier.send(msg)
        return

    if low.startswith("stack "):
        try:
            val = float(low.split()[1])
            ok, msg = await apply_setting(database, "desk.paper_start_stack", val)
            await notifier.send(msg)
        except Exception:
            await notifier.send("Usage: stack 1240")
        return

    # ----- generic setters -----
    SETTERS = {
        "liquidity": "scanner.min_liquidity_usd",
        "liq": "scanner.min_liquidity_usd",
        "age": "scanner.min_pool_age_min",
        "pool age": "scanner.min_pool_age_min",
        "top10": "scanner.max_top10_pct",
        "h1": "scanner.max_h1_change_pct",
        "stop": "risk.stop_pct",
        "trail": "risk.trail_pct",
        "trail start": "risk.trail_start_pct",
        "timeout": "risk.timeout_h",
        "stack pct": "executor.stack_pct",
        "min ticket": "executor.min_ticket_usd",
        "alive": "analyst.min_alive_6h",
        "organic": "analyst.min_organic",
        "chase": "analyst.max_chase",
        "score": "analyst.min_score",
    }

    if low.startswith("set "):
        # set liquidity 15000   /   set age 5   /   set chase 0.4
        parts = low.split()
        if len(parts) >= 3:
            # try multi-word keys first
            for n in (3, 2, 1):
                if len(parts) > n:
                    key_name = " ".join(parts[1:1+n])
                    if key_name in SETTERS:
                        try:
                            val = float(parts[1+n])
                            cfg_key = SETTERS[key_name]
                            ok, msg = await apply_setting(database, cfg_key, val)
                            await notifier.send(msg if ok else f"Failed: {msg}")
                            return
                        except (ValueError, IndexError):
                            pass
        await notifier.send(
            "Usage: set <name> <value>\n"
            "Names: liquidity, age, top10, h1, stop, trail, trail start, timeout,\n"
            "stack pct, min ticket, alive, organic, chase, score"
        )
        return

    if low in ("settings", "/settings"):
        lines = ["All settings"]
        groups = {
            "Scanner": ["scanner.min_liquidity_usd", "scanner.max_top10_pct", "scanner.max_h1_change_pct",
                        "scanner.min_pool_age_min", "scanner.max_wait_min", "scanner.poll_s"],
            "Auditor": ["auditor.max_dev_pct", "auditor.max_top10_pct", "auditor.min_lp_locked_pct",
                        "auditor.min_pool_age_min", "auditor.max_bundled", "auditor.max_delegated_accounts"],
            "Analyst": ["analyst.mode", "analyst.min_alive_6h", "analyst.min_organic", "analyst.max_chase",
                        "analyst.min_score", "analyst.timeout_s"],
            "Executor": ["executor.stack_pct", "executor.max_pool_pct", "executor.min_ticket_usd",
                         "executor.below_min"],
            "Risk": ["risk.stop_pct", "risk.trail_start_pct", "risk.trail_pct", "risk.timeout_h",
                     "risk.timeout_min_gain_pct", "risk.poll_s"],
            "Desk": ["desk.mode", "desk.paper_start_stack", "desk.report_time", "desk.fomo_handle"],
        }
        for group, keys in groups.items():
            lines.append(f"\n{group}")
            for k in keys:
                short = k.split(".", 1)[-1]
                lines.append(f"  {short}: {config.get(k)}")
        await notifier.send("\n".join(lines))
        return

    # ----- pause / resume -----
    if low.startswith("pause ") or low.startswith("resume "):
        parts = low.split()
        if len(parts) < 2:
            await notifier.send("Usage: pause Scanner | resume Auditor")
            return
        action, agent = parts[0], parts[1].capitalize()
        valid = {"Scanner", "Auditor", "Analyst", "Executor", "Risk"}
        if agent not in valid:
            await notifier.send(f"Unknown agent. Use one of: {', '.join(valid)}")
            return
        if action == "pause":
            if agent == "Risk":
                pos = await dbmod.get_open_positions(database)
                if pos:
                    await notifier.send("Risk cannot be paused while a position is open.")
                    return
            config.PAUSED.add(agent.lower())
            await notifier.send(f"{agent} paused.")
        else:
            config.PAUSED.discard(agent.lower())
            await notifier.send(f"{agent} resumed.")
        return

    # ----- buy / sell / why X -----
    async def resolve_x(x: str) -> list[dict]:
        """Return list of matching coins (mint, name, symbol)."""
        x = x.strip()
        if not x:
            return []
        # exact mint
        row = await database.fetchone(
            "SELECT mint, name, symbol FROM coins WHERE mint=? OR name=? OR symbol=? LIMIT 5",
            (x, x, x),
        )
        if row:
            return [dict(row)]
        # partial / case-insensitive
        rows = await database.fetchall(
            "SELECT mint, name, symbol FROM coins WHERE "
            "LOWER(name) LIKE ? OR LOWER(symbol) LIKE ? OR mint LIKE ? LIMIT 5",
            (f"%{x.lower()}%", f"%{x.lower()}%", f"%{x}%"),
        )
        return [dict(r) for r in rows]

    if low.startswith("buy ") or low.startswith("/buy "):
        x = raw.split(None, 1)[1] if len(raw.split(None, 1)) > 1 else ""
        matches = await resolve_x(x)
        if not matches:
            await notifier.send(f"Unknown coin '{x}'. Send the mint address.")
            return
        if len(matches) > 1:
            lines = ["Multiple matches:"]
            for m in matches:
                lines.append(f"  {m.get('name') or m['mint'][:8]} · {links.coin_url(m['mint'])}")
            await notifier.send("\n".join(lines))
            return
        mint = matches[0]["mint"]
        name = matches[0].get("name") or mint[:8]
        # was it pushed tonight?
        sig = await database.fetchone(
            "SELECT * FROM signals WHERE mint=? AND status IN ('sent','bought') ORDER BY ts DESC LIMIT 1",
            (mint,),
        )
        url = links.coin_url(mint)
        if sig:
            text = f"Resend: Buy {name} · ${sig['size_usd']:.2f}\n{url}"
            buttons = [[{"text": "Buy on FOMO", "url": url}]]
            await notifier.send(text, buttons=buttons)
        else:
            await notifier.send(
                f"{name} was never pushed tonight.\n"
                f"not sized, not on the desk\n"
                f"{url}\n"
                "(Full Auditor re-run on demand coming next.)"
            )
        return

    if low.startswith("sell ") or low.startswith("/sell "):
        x = raw.split(None, 1)[1] if len(raw.split(None, 1)) > 1 else ""
        matches = await resolve_x(x)
        if not matches:
            await notifier.send(f"Unknown coin '{x}'. Send the mint.")
            return
        mint = matches[0]["mint"]
        name = matches[0].get("name") or mint[:8]
        pos = await database.fetchone(
            "SELECT * FROM positions WHERE mint=? AND closed_at IS NULL", (mint,)
        )
        if not pos:
            await notifier.send(f"No open position on {name}.")
            return
        url = links.coin_url(mint)
        buttons = [[{"text": "Sell on FOMO", "url": url}]]
        await notifier.send(f"Sell {name} · open position\n{url}", buttons=buttons)
        return

    if low.startswith("why ") or low.startswith("/why "):
        x = raw.split(None, 1)[1] if len(raw.split(None, 1)) > 1 else ""
        matches = await resolve_x(x)
        if not matches:
            await notifier.send(f"Unknown coin '{x}'.")
            return
        mint = matches[0]["mint"]
        name = matches[0].get("name") or mint[:8]
        # last rejection or exit
        act = await database.fetchone(
            "SELECT * FROM activity WHERE mint=? AND kind IN ('rejected','stopped','sold') ORDER BY id DESC LIMIT 1",
            (mint,),
        )
        if act:
            await notifier.send(
                f"{name}\n"
                f"{act['agent']} · {act['subtitle']}\n"
                f"{act['ts']}\n"
                f"{links.coin_url(mint)}"
            )
        else:
            # check audit layers
            layers = await database.fetchall(
                "SELECT layer, name, value_text, pass FROM audits WHERE mint=? ORDER BY layer",
                (mint,),
            )
            if layers:
                lines = [f"{name} audit:"]
                for L in layers:
                    mark = "✓" if L["pass"] else "✗"
                    lines.append(f"  {mark} {L['name']}: {L['value_text']}")
                lines.append(links.coin_url(mint))
                await notifier.send("\n".join(lines))
            else:
                await notifier.send(f"No decision found for {name}.\n{links.coin_url(mint)}")
        return

    # ----- unknown -----
    await notifier.send(
        "Commands:\n"
        "status · paper · LIVE · invite · report · metrics · settings\n"
        "set liquidity 15000 · set age 5 · set stop 8 · set chase 0.4\n"
        "stack 1240 · buy X · sell X · why X\n"
        "pause Scanner · resume Auditor"
    )


async def night_report_loop(database, notifier) -> None:
    """Run the morning report once per day at settings.report_time."""
    import report as reportmod
    # Don't fire the report just because the desk (re)started after report_time.
    _now = datetime.now(timezone.utc)
    _hh, _mm = map(int, config.get("desk.report_time", "08:00").split(":"))
    last_sent: str | None = (
        _now.strftime("%Y-%m-%d") if _now >= _now.replace(hour=_hh, minute=_mm, second=0, microsecond=0) else None
    )
    while not bus.shutdown_event.is_set():
        try:
            now = datetime.now(timezone.utc)
            rt = config.get("desk.report_time", "08:00")
            hh, mm = map(int, rt.split(":"))
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            key = target.strftime("%Y-%m-%d")
            if now >= target and last_sent != key:
                await reportmod.send_report(database, notifier)
                last_sent = key
                log.info("morning report sent for %s", key)
        except Exception as e:
            log.exception("night report error: %s", e)
        await asyncio.sleep(60)


async def health_loop(database, notifier) -> None:
    """Hourly health check (STEP 12).
    If any agent heartbeat is older than 2 min, alert on Telegram.
    """
    agents = ("scanner", "auditor", "analyst", "executor", "risk")
    while not bus.shutdown_event.is_set():
        try:
            await asyncio.sleep(3600)  # hourly
            now = datetime.now(timezone.utc)
            stale = []
            for agent in agents:
                row = await database.fetchone(
                    "SELECT ts FROM heartbeats WHERE agent=?", (agent,)
                )
                if not row:
                    stale.append((agent, 999))
                    continue
                try:
                    hb = datetime.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    age_min = (now - hb).total_seconds() / 60
                    if age_min > 2:
                        stale.append((agent, int(age_min)))
                except Exception:
                    stale.append((agent, 999))
            if stale:
                lines = ["Health check:"]
                for agent, mins in stale:
                    lines.append(f"Restarted {agent}, down {mins} min")
                await notifier.send("\n".join(lines))
                log.warning("health: stale agents %s", stale)
            else:
                log.info("health: all agents alive")
        except Exception as e:
            log.exception("health loop error: %s", e)


async def main() -> None:
    Path(config.__file__).parent.joinpath("logs").mkdir(exist_ok=True)
    database = await dbmod.connect()
    # load settings from db
    rows = await dbmod.load_settings(database)
    config.load_from_db(rows)
    # ensure paper start balance
    bal = await dbmod.get_balance(database)
    if bal <= 0:
        start = config.get_float("desk.paper_start_stack")
        await dbmod.write_balance(database, start)
        log.info("PAPER balance initialised at $%.2f", start)

    notifier = Notifier()
    log.info("Desk starting · mode=%s · handle=%s · plan=B", config.mode(), config.fomo_handle())

    async def on_cmd(cmd, text, chat_id):
        await handle_command(cmd, text, chat_id, database, notifier)

    await asyncio.gather(
        scanner.run(database),
        auditor.run(database),
        analyst.run(database),
        executor.run(database, notifier),
        risk.run(database, notifier),
        notifier.poll(on_cmd),
        api.writer_loop(database),
        night_report_loop(database, notifier),
        health_loop(database, notifier),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        bus.shutdown_event.set()
        log.info("shutdown")
