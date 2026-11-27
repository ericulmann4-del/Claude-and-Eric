"""
AGENT 3 · ANALYST
Builds a state, asks Jev 4 noul questions (or rules mode), applies the gate in code.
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

log = logging.getLogger("analyst")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


async def _dex_fresh(client: httpx.AsyncClient, mint: str) -> dict | None:
    try:
        r = await client.get(f"https://api.dexscreener.com/tokens/v1/solana/{mint}", timeout=12)
        r.raise_for_status()
        data = r.json()
        return fields.dex_pair(data)
    except Exception as e:
        log.warning("dex fresh %s: %s", mint[:8], e)
        return None


def _build_state(name: str, age: int, pair: dict, audit: dict) -> str:
    liq = fields.dex_liquidity_usd(pair) or 0
    mcap = fields.dex_market_cap(pair) or 0
    b5 = fields.dex_buys_m5(pair) or 0
    s5 = fields.dex_sells_m5(pair) or 0
    v5 = fields.dex_volume_m5(pair) or 0
    p5 = fields.dex_price_change_m5(pair) or 0
    b1 = fields.dex_buys_h1(pair) or 0
    s1 = fields.dex_sells_h1(pair) or 0
    v1 = fields.dex_volume_h1(pair) or 0
    p1 = fields.dex_price_change_h1(pair) or 0
    # from audit layers
    top10 = next((L["value"] for L in audit.get("layers", []) if L["n"] == 4), "n/a")
    dev = next((L["value"] for L in audit.get("layers", []) if L["n"] == 3), "n/a")
    lp = next((L["value"] for L in audit.get("layers", []) if L["n"] == 5), "n/a")
    bund = next((L["value"] for L in audit.get("layers", []) if L["n"] == 7), "n/a")
    delg = next((L["value"] for L in audit.get("layers", []) if L["n"] == 8), "n/a")
    return (
        f"Coin {name} on Solana, graduated {age} min ago. Liquidity ${liq:,.0f}. Market cap ${mcap:,.0f}. "
        f"Last 5 min: {b5} buys, {s5} sells, volume ${v5:,.0f}, price {p5}%. "
        f"Last 1h: {b1} buys, {s1} sells, volume ${v1:,.0f}, price {p1}%. "
        f"Top 10 hold {top10}. Dev holds {dev}. LP {lp}. Bundled {bund}. Delegations {delg}."
    )[:3000]


async def _call_jev(client: httpx.AsyncClient, state: str) -> dict:
    key = config.TYPESAFE_API_KEY
    if not key:
        raise RuntimeError("no Jev key")
    payload = {
        "model": "jev-latest",
        "state": state,
        "questions": {
            "alive_6h": {"type": "noul", "instructions": "This coin is still actively traded 6 hours from now"},
            "organic": {"type": "noul", "instructions": "Most buyers in the last 30 minutes are separate real wallets"},
            "flush": {"type": "noul", "instructions": "Price just flushed down and buyers are absorbing it"},
            "chase": {"type": "noul", "instructions": "This entry is chasing a green candle that already ran"},
        },
    }
    r = await client.post(
        "https://api.typesafe.ai/v1/systemone",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=config.get_int("analyst.timeout_s"),
    )
    r.raise_for_status()
    return r.json()


def _rules_answers(pair: dict, audit: dict) -> dict[str, float]:
    v1 = fields.dex_volume_h1(pair) or 0
    b1 = fields.dex_buys_h1(pair) or 0
    p5 = fields.dex_price_change_m5(pair) or 0
    b5 = fields.dex_buys_m5(pair) or 0
    s5 = fields.dex_sells_m5(pair) or 0
    p1 = fields.dex_price_change_h1(pair) or 0
    alive = _clamp(v1 / config.get_float("analyst.rules.alive_volume_h1"))
    organic = _clamp(b1 / config.get_float("analyst.rules.organic_buys_h1"))
    # bundled penalty
    bund_layer = next((L for L in audit.get("layers", []) if L["n"] == 7), None)
    if bund_layer and "bundled" in (bund_layer.get("value") or "").lower():
        organic *= config.get_float("analyst.rules.bundled_penalty")
    drop = config.get_float("analyst.rules.flush_drop_m5_pct")
    if p5 <= -drop and b5 >= s5:
        flush = 1.0
    elif p5 < 0:
        flush = 0.5
    else:
        flush = 0.0
    chase = _clamp(p1 / config.get_float("analyst.rules.chase_h1_pct"))
    return {"alive_6h": alive, "organic": organic, "flush": flush, "chase": chase}


def _gate(answers: dict[str, float]) -> tuple[bool, int, list[str]]:
    failed = []
    if answers["alive_6h"] < config.get_float("analyst.min_alive_6h"):
        failed.append(f"alive_6h {answers['alive_6h']:.2f}")
    if answers["organic"] < config.get_float("analyst.min_organic"):
        failed.append(f"organic {answers['organic']:.2f}")
    if answers["chase"] > config.get_float("analyst.max_chase"):
        failed.append(f"chase {answers['chase']:.2f}")
    score = round(100 * (answers["alive_6h"] + answers["organic"] + answers["flush"] + (1 - answers["chase"])) / 4)
    if score < config.get_int("analyst.min_score"):
        failed.append(f"score {score}")
    return (len(failed) == 0, score, failed)


async def analyse(audit: dict, database) -> dict:
    mint = audit["mint"]
    name = audit.get("name") or mint[:8]
    age = audit.get("ageMin") or 0
    mode = config.get("analyst.mode", "rules")

    async with httpx.AsyncClient() as client:
        pair = await _dex_fresh(client, mint)
        if not pair:
            return {
                "agent": "analyst", "mint": mint, "answers": {}, "score": 0,
                "passed": False, "failed": ["no price"], "model": mode, "inputTokens": 0,
                "name": name,
            }

        state = _build_state(name, age, pair, audit)
        answers: dict[str, float] = {}
        model = mode
        tokens = 0

        if mode == "jev":
            try:
                resp = await _call_jev(client, state)
                for k in ("alive_6h", "organic", "flush", "chase"):
                    noul = resp.get("answers", {}).get(k, {}).get("noul")
                    if noul is None or not (0 <= float(noul) <= 1):
                        raise ValueError(f"bad answer {k}={noul}")
                    answers[k] = float(noul)
                model = resp.get("model", "jev")
                tokens = resp.get("usage", {}).get("input_tokens", 0)
            except Exception as e:
                log.warning("jev error %s: %s", mint[:8], e)
                return {
                    "agent": "analyst", "mint": mint, "answers": {}, "score": 0,
                    "passed": False, "failed": ["no answer"], "model": "jev", "inputTokens": 0,
                    "name": name,
                }
        else:
            answers = _rules_answers(pair, audit)
            model = "rules"
            tokens = 0

        passed, score, failed = _gate(answers)
        ts = _now_iso()
        await database.execute(
            "INSERT INTO verdicts(mint, ts, alive_6h, organic, flush, chase, score, pass, reason, input_tokens) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (mint, ts, answers.get("alive_6h"), answers.get("organic"), answers.get("flush"),
             answers.get("chase"), score, 1 if passed else 0, failed[0] if failed else None, tokens),
        )
        await database.commit()

        result = {
            "agent": "analyst",
            "mint": mint,
            "answers": answers,
            "score": score,
            "passed": passed,
            "failed": failed,
            "model": model,
            "inputTokens": tokens,
            "name": name,
            "symbol": audit.get("symbol"),
            "pool": audit.get("pool"),
            "liquidityUsd": fields.dex_liquidity_usd(pair),
            "priceUsd": fields.dex_price_usd(pair),
            "ageMin": age,
        }
        log.info("%s %s score=%s passed=%s failed=%s", ts, mint[:8], score, passed, failed)
        return result


async def run(database) -> None:
    log.info("Analyst starting (mode=%s)", config.get("analyst.mode"))
    while not bus.shutdown_event.is_set():
        if "analyst" in config.PAUSED:
            await asyncio.sleep(5)
            continue
        try:
            audit = await asyncio.wait_for(bus.get_auditor(), timeout=5)
            result = await analyse(audit, database)
            if result["passed"]:
                await bus.put_analyst(result)
            else:
                name = result.get("name") or result["mint"][:8]
                rule = result["failed"][0] if result["failed"] else "reject"
                agent_label = "Analyst (rules)" if result.get("model") == "rules" else "Analyst"
                await dbmod.add_activity(
                    database, "rejected", result["mint"], "analyst",
                    f"Rejected {name}", f"{agent_label} · {rule}", "Skipped",
                )
            await dbmod.heartbeat(database, "analyst")
        except asyncio.TimeoutError:
            await dbmod.heartbeat(database, "analyst")
        except Exception as e:
            log.exception("analyst error: %s", e)
            await asyncio.sleep(2)
