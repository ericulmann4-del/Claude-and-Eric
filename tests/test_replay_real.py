"""
test_replay with REAL recent graduations.
Pulls live DexScreener + RugCheck data and runs each coin through Auditor → Analyst.
"""

from __future__ import annotations
import asyncio
import httpx
from datetime import datetime, timezone

import config
import db as dbmod
import fields
from agents.auditor import audit
from agents.analyst import analyse


async def fetch_pair(client: httpx.AsyncClient, mint: str) -> dict | None:
    try:
        r = await client.get(f"https://api.dexscreener.com/tokens/v1/solana/{mint}", timeout=15)
        r.raise_for_status()
        data = r.json()
        return fields.dex_pair(data)
    except Exception as e:
        print(f"  dex fail {mint[:8]}: {e}")
        return None


async def run():
    database = await dbmod.connect()
    config.set_setting("desk.mode", "PAPER", who="replay")
    config.set_setting("analyst.mode", "rules", who="replay")  # deterministic

    mints = open("/tmp/real_mints.txt").read().strip().splitlines()[:5]
    print(f"=== real replay: {len(mints)} coins ===\n")

    async with httpx.AsyncClient() as client:
        for mint in mints:
            pair = await fetch_pair(client, mint)
            if not pair:
                continue
            name = fields.dex_name(pair) or mint[:8]
            symbol = fields.dex_symbol(pair) or "?"
            liq = fields.dex_liquidity_usd(pair) or 0
            created = fields.dex_pair_created_at(pair)
            age = 0
            if created:
                age = int((datetime.now(timezone.utc).timestamp() * 1000 - created) / 60000)

            print(f"--- {name} ({symbol}) liq=${liq:,.0f} age={age}m ---")

            # Scanner filter
            if liq < config.get_float("scanner.min_liquidity_usd"):
                await dbmod.add_activity(
                    database, "rejected", mint, "scanner",
                    f"Rejected {name}", f"Scanner · liq ${liq/1000:.1f}K", "Skipped",
                )
                print(f"  Scanner killed: liq ${liq/1000:.1f}K")
                continue
            if age < config.get_int("scanner.min_pool_age_min"):
                await dbmod.add_activity(
                    database, "rejected", mint, "scanner",
                    f"Rejected {name}", f"Scanner · age {age}m", "Skipped",
                )
                print(f"  Scanner killed: age {age}m")
                continue

            scan = {
                "mint": mint,
                "name": name,
                "symbol": symbol,
                "pool": fields.dex_pool(pair),
                "ageMin": age,
                "liquidityUsd": liq,
                "h1ChangePct": fields.dex_price_change_h1(pair) or 0,
            }

            # Real Auditor
            result = await audit(mint, scan, database)
            if not result["passed"]:
                await dbmod.add_activity(
                    database, "rejected", mint, "auditor",
                    f"Rejected {name}", f"Auditor · {result['reason']}", "Skipped",
                )
                print(f"  Auditor rejected: {result['reason']}")
                continue

            # Real Analyst (rules mode)
            verdict = await analyse(result, database)
            if not verdict["passed"]:
                rule = verdict["failed"][0] if verdict["failed"] else "reject"
                await dbmod.add_activity(
                    database, "rejected", mint, "analyst",
                    f"Rejected {name}", f"Analyst · {rule}", "Skipped",
                )
                print(f"  Analyst rejected: {rule}")
                continue

            # Would be a PAPER buy
            await dbmod.add_activity(
                database, "bought", mint, "executor",
                f"Bought {name}", "Executor · PAPER fill", "$47.50",
            )
            print(f"  Passed → PAPER buy")

    print("\n=== ACTIVITY (real replay) ===")
    rows = await database.fetchall(
        "SELECT ts, kind, agent, title, subtitle, value FROM activity ORDER BY id DESC LIMIT 12"
    )
    for row in rows:
        print(f"{row['ts']}  {row['kind']:10}  {row['agent']:10}  {row['title']}  |  {row['subtitle']}")

    print("\n=== done ===")


if __name__ == "__main__":
    asyncio.run(run())
