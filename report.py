"""
Morning Page (STEP 12).
Generates a text report of the night for Telegram.
"""

from __future__ import annotations
import time
from datetime import datetime, timezone, timedelta
from typing import Any

import config
import links


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _night_start() -> str:
    """ISO start of the current night (report_time yesterday or today)."""
    report_h, report_m = map(int, config.get("desk.report_time", "08:00").split(":"))
    now = _now()
    today_report = now.replace(hour=report_h, minute=report_m, second=0, microsecond=0)
    if now < today_report:
        start = today_report - timedelta(days=1)
    else:
        start = today_report
    return start.strftime("%Y-%m-%dT%H:%M:%SZ")


async def build_report(database) -> str:
    """Return the full night report as a Telegram-friendly text."""
    since = _night_start()
    lines: list[str] = []
    lines.append(f"Morning report · since {since[:16]}")
    lines.append("")

    # Closed positions (trades)
    positions = await database.fetchall(
        "SELECT p.*, c.name, c.symbol FROM positions p "
        "LEFT JOIN coins c ON c.mint = p.mint "
        "WHERE p.closed_at IS NOT NULL AND p.closed_at >= ? "
        "ORDER BY p.closed_at",
        (since,),
    )
    red = [dict(r) for r in positions if (r["pnl_usd"] or 0) < 0]
    green = [dict(r) for r in positions if (r["pnl_usd"] or 0) >= 0]

    def fmt_trade(p: dict) -> str:
        name = p.get("name") or p.get("symbol") or p["mint"][:8]
        pnl = p.get("pnl_usd") or 0
        pct = 0.0
        if p.get("entry_price") and p.get("exit_price"):
            pct = (p["exit_price"] - p["entry_price"]) / p["entry_price"] * 100
        sign = "+" if pnl >= 0 else ""
        reason = p.get("exit_reason") or "?"
        url = links.coin_url(p["mint"])
        return (
            f"{name} · {sign}${pnl:.2f} ({sign}{pct:.1f}%) · {reason}\n"
            f"  entry ${p['entry_price']:.6g} → exit ${p['exit_price']:.6g}\n"
            f"  {url}"
        )

    if red:
        lines.append("🔴 Red trades")
        for p in red:
            lines.append(fmt_trade(p))
            lines.append("")
    else:
        lines.append("🔴 Red trades: none")
        lines.append("")

    if green:
        lines.append("🟢 Green trades")
        for p in green:
            lines.append(fmt_trade(p))
            lines.append("")
    else:
        lines.append("🟢 Green trades: none")
        lines.append("")

    # Coins seen
    coins = await database.fetchall(
        "SELECT COUNT(DISTINCT mint) AS n FROM scans WHERE ts >= ?", (since,)
    )
    n_coins = coins[0]["n"] if coins else 0
    lines.append(f"Coins seen: {n_coins}")

    # Scanner kills by reason
    kills = await database.fetchall(
        "SELECT reason, COUNT(*) AS n FROM scans "
        "WHERE verdict='kill' AND ts >= ? GROUP BY reason ORDER BY n DESC",
        (since,),
    )
    if kills:
        lines.append("Scanner kills:")
        for r in kills:
            lines.append(f"  {r['reason'] or 'unknown'}: {r['n']}")
    else:
        lines.append("Scanner kills: none")
    lines.append("")

    # Auditor refusals by layer
    audits = await database.fetchall(
        "SELECT name, value_text, COUNT(*) AS n FROM audits "
        "WHERE pass=0 AND ts >= ? GROUP BY name, value_text ORDER BY n DESC LIMIT 15",
        (since,),
    )
    if audits:
        lines.append("Auditor refusals:")
        for a in audits:
            lines.append(f"  {a['name']}: {a['value_text']} ({a['n']})")
    else:
        lines.append("Auditor refusals: none")
    lines.append("")

    # Analyst rejects
    rejects = await database.fetchall(
        "SELECT reason, COUNT(*) AS n FROM verdicts "
        "WHERE pass=0 AND ts >= ? GROUP BY reason ORDER BY n DESC LIMIT 10",
        (since,),
    )
    if rejects:
        lines.append("Analyst rejects:")
        for r in rejects:
            lines.append(f"  {r['reason'] or 'unknown'}: {r['n']}")
    else:
        lines.append("Analyst rejects: none")
    lines.append("")

    # Jev usage
    jev = await database.fetchone(
        "SELECT COALESCE(SUM(input_tokens),0) AS tokens FROM verdicts WHERE ts >= ? AND input_tokens > 0",
        (since,),
    )
    tokens = jev["tokens"] if jev else 0
    # rough cost: $0.042 per 1M input tokens
    cost = tokens * 0.042 / 1_000_000
    lines.append(f"Jev tokens: {tokens:,} · ~${cost:.4f}")

    # Fees
    fees = await database.fetchone(
        "SELECT COALESCE(SUM(fees_usd),0) AS f FROM positions WHERE closed_at >= ?",
        (since,),
    )
    lines.append(f"Fees paid: ${fees['f']:.2f}" if fees else "Fees paid: $0.00")
    lines.append("")

    # Footer
    lines.append("New to FOMO? " + links.SIGNUP_URL)
    return "\n".join(lines)


async def clear_skips(database) -> None:
    await database.execute("DELETE FROM skips")


async def send_report(database, notifier) -> None:
    """Build, send, and clear skips."""
    text = await build_report(database)
    # Telegram max ~4096 chars; split if needed
    if len(text) <= 4000:
        await notifier.send(text)
    else:
        # simple split
        chunks = [text[i:i+3800] for i in range(0, len(text), 3800)]
        for c in chunks:
            await notifier.send(c)
    await clear_skips(database)
