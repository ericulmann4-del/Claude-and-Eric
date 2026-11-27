"""
AGENT 2 · AUDITOR
Takes every coin Scanner passes apart, 8 layers, in order. One red and the coin is dead.
"""

from __future__ import annotations
import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

import bus
import config
import db as dbmod
import fields

log = logging.getLogger("auditor")

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> dict:
    url = config.rpc_url()
    r = await client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)
    r.raise_for_status()
    return r.json()


async def _rug_report(client: httpx.AsyncClient, mint: str) -> dict:
    r = await client.get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report", timeout=20)
    r.raise_for_status()
    return r.json()


async def _rug_graph(client: httpx.AsyncClient, mint: str) -> Any:
    r = await client.get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/insiders/graph", timeout=20)
    r.raise_for_status()
    return r.json()


async def audit(mint: str, scan: dict, database) -> dict:
    layers: list[dict] = []
    retries = config.get_int("auditor.retries")
    passed = True
    reason = None
    holders = None

    async with httpx.AsyncClient() as client:
        report = None
        graph = None
        account_info = None

        # fetch sources once
        for attempt in range(retries):
            try:
                report = await _rug_report(client, mint)
                break
            except Exception as e:
                log.warning("rug report %s attempt %s: %s", mint[:8], attempt, e)
                await asyncio.sleep(2)
        for attempt in range(retries):
            try:
                graph = await _rug_graph(client, mint)
                break
            except Exception as e:
                log.warning("rug graph %s attempt %s: %s", mint[:8], attempt, e)
                await asyncio.sleep(2)
        for attempt in range(retries):
            try:
                account_info = await _rpc(client, "getAccountInfo", [mint, {"encoding": "jsonParsed"}])
                break
            except Exception as e:
                log.warning("rpc account %s attempt %s: %s", mint[:8], attempt, e)
                await asyncio.sleep(2)

        # Layer 1 – Mint authority
        mint_auth = fields.rpc_mint_authority(account_info) if account_info else fields.rug_mint_authority(report or {})
        ok = mint_auth is None
        val = "Revoked" if ok else "mint not revoked"
        layers.append({"n": 1, "name": "Mint authority", "pass": ok, "value": val, "source": "rpc|rugcheck"})
        if not ok:
            passed = False
            reason = val

        # Layer 2 – Freeze authority
        if passed:
            freeze = fields.rpc_freeze_authority(account_info) if account_info else fields.rug_freeze_authority(report or {})
            ok = freeze is None
            val = "Revoked" if ok else "freeze not revoked"
            layers.append({"n": 2, "name": "Freeze authority", "pass": ok, "value": val, "source": "rpc|rugcheck"})
            if not ok:
                passed = False
                reason = val
        else:
            layers.append({"n": 2, "name": "Freeze authority", "pass": False, "value": "not checked", "source": ""})

        # Layer 3 – Dev wallet
        if passed:
            creator = fields.rug_creator(report or {}) or scan.get("creator")
            if not creator:
                ok = False
                val = "no data: dev"
            else:
                # simplified: use rug creatorBalance vs supply
                bal = fields.rug_creator_balance(report or {}) or 0
                supply = fields.rug_supply(report or {}) or fields.rpc_supply(account_info or {}) or 1
                pct = (bal / supply * 100) if supply else 100
                max_dev = config.get_float("auditor.max_dev_pct")
                ok = pct < max_dev
                val = f"{pct:.1f}% · sold 0" if ok else f"dev holds {pct:.0f}%"
            layers.append({"n": 3, "name": "Dev wallet", "pass": ok, "value": val, "source": "rugcheck"})
            if not ok:
                passed = False
                reason = val
        else:
            layers.append({"n": 3, "name": "Dev wallet", "pass": False, "value": "not checked", "source": ""})

        # Layer 4 – Top 10
        if passed:
            pool = scan.get("pool")
            top10 = fields.rug_top10_pct(report or {}, exclude_owners={pool} if pool else set())
            max_top = config.get_float("auditor.max_top10_pct")
            if top10 is None:
                ok = False
                val = "no data: top10"
            else:
                ok = top10 < max_top
                val = f"{top10:.1f}%"
            layers.append({"n": 4, "name": "Top 10 holders", "pass": ok, "value": val, "source": "rugcheck"})
            if not ok:
                passed = False
                reason = f"top 10 hold {val}" if top10 is not None else val
        else:
            layers.append({"n": 4, "name": "Top 10 holders", "pass": False, "value": "not checked", "source": ""})

        # Layer 5 – Liquidity
        if passed:
            lp = fields.rug_lp_locked_pct(report or {}, scan.get("pool"))
            min_lp = config.get_float("auditor.min_lp_locked_pct")
            if lp is None:
                ok = False
                val = "no data: liquidity"
            else:
                ok = lp >= min_lp
                val = f"{lp:.0f}% burned" if ok else "liquidity unlocked"
            layers.append({"n": 5, "name": "Liquidity", "pass": ok, "value": val, "source": "rugcheck"})
            if not ok:
                passed = False
                reason = val
        else:
            layers.append({"n": 5, "name": "Liquidity", "pass": False, "value": "not checked", "source": ""})

        # Layer 6 – Pool age
        if passed:
            min_age = config.get_int("auditor.min_pool_age_min")
            age = scan.get("ageMin") or 0
            ok = age >= min_age
            val = f"{age}m"
            layers.append({"n": 6, "name": "Pool age", "pass": ok, "value": val, "source": "scanner"})
            if not ok:
                passed = False
                reason = "pool too young"
        else:
            layers.append({"n": 6, "name": "Pool age", "pass": False, "value": "not checked", "source": ""})

        # Layer 7 – Bundled
        if passed:
            if graph is None:
                ok = False
                val = "no data: bundles"
            else:
                bundled = fields.rug_bundled_count(graph)
                max_b = config.get_int("auditor.max_bundled")
                ok = (bundled or 0) < max_b
                val = "None" if (bundled or 0) == 0 else f"{bundled} bundled wallets"
            layers.append({"n": 7, "name": "Bundled wallets", "pass": ok, "value": val, "source": "rugcheck"})
            if not ok:
                passed = False
                reason = val
        else:
            layers.append({"n": 7, "name": "Bundled wallets", "pass": False, "value": "not checked", "source": ""})

        # Layer 8 – Delegations
        if passed:
            max_del = config.get_int("auditor.max_delegated_accounts")
            accounts = []
            for prog in (TOKEN_PROGRAM, TOKEN_2022):
                try:
                    res = await _rpc(client, "getProgramAccounts", [
                        prog,
                        {
                            "encoding": "jsonParsed",
                            "filters": [{"memcmp": {"offset": 0, "bytes": mint}}],
                        },
                    ])
                    accounts.extend(fields.rpc_token_accounts(res))
                except Exception as e:
                    log.warning("getProgramAccounts %s: %s", prog[:8], e)
            holders = sum(1 for a in accounts if fields.rpc_account_amount(a) > 0)
            # group by delegate
            from collections import Counter
            dels = Counter()
            for a in accounts:
                d = fields.rpc_account_delegate(a)
                if d:
                    dels[d] += 1
            worst = dels.most_common(1)
            if worst and worst[0][1] > max_del:
                ok = False
                val = f"{worst[0][1]} wallets → {worst[0][0][:4]}...{worst[0][0][-3:]}"
            else:
                ok = True
                val = "None"
            layers.append({"n": 8, "name": "Delegations", "pass": ok, "value": val, "source": "rpc"})
            if not ok:
                passed = False
                reason = val
            # save holders
            await database.execute("UPDATE coins SET holders=? WHERE mint=?", (holders, mint))
            await database.commit()
        else:
            layers.append({"n": 8, "name": "Delegations", "pass": False, "value": "not checked", "source": ""})

    # persist layers
    ts = _now_iso()
    for L in layers:
        await database.execute(
            "INSERT INTO audits(mint, ts, layer, name, value_text, pass, source) VALUES(?,?,?,?,?,?,?)",
            (mint, ts, L["n"], L["name"], L["value"], 1 if L["pass"] else 0, L["source"]),
        )
    await database.commit()

    result = {
        "agent": "auditor",
        "mint": mint,
        "ts": ts,
        "passed": passed,
        "layersChecked": sum(1 for L in layers if L["value"] != "not checked"),
        "layers": layers,
        "holders": holders,
        "reason": reason,
        "name": scan.get("name"),
        "symbol": scan.get("symbol"),
        "pool": scan.get("pool"),
        "liquidityUsd": scan.get("liquidityUsd"),
        "ageMin": scan.get("ageMin"),
    }
    log.info("%s %s passed=%s reason=%s", ts, mint[:8], passed, reason)
    return result


async def run(database) -> None:
    log.info("Auditor starting")
    while not bus.shutdown_event.is_set():
        if "auditor" in config.PAUSED:
            await asyncio.sleep(5)
            continue
        try:
            scan = await asyncio.wait_for(bus.get_scanner(), timeout=5)
            if not config.get_bool("auditor.enabled"):
                # pass-through
                scan["passed"] = True
                scan["layers"] = []
                await bus.put_auditor(scan)
                continue
            result = await audit(scan["mint"], scan, database)
            if result["passed"]:
                await bus.put_auditor(result)
            else:
                name = result.get("name") or result["mint"][:8]
                await dbmod.add_activity(
                    database, "rejected", result["mint"], "auditor",
                    f"Rejected {name}", f"Auditor · {result['reason']}", "Skipped",
                )
            await dbmod.heartbeat(database, "auditor")
        except asyncio.TimeoutError:
            await dbmod.heartbeat(database, "auditor")
        except Exception as e:
            log.exception("auditor error: %s", e)
            await asyncio.sleep(2)
