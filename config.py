"""
Settings with defaults, validation, change log.
All numbers in [brackets] in the agent prompts live here.
"""

from __future__ import annotations
import os
import json
import time
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

# ---------------------------------------------------------------------------
# Secrets (server only – never printed, never in web/, never in API responses)
# ---------------------------------------------------------------------------
TYPESAFE_API_KEY = os.getenv("TYPESAFE_API_KEY", "")
TG_TOKEN = os.getenv("TG_TOKEN", "")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
APP_TOKEN = os.getenv("APP_TOKEN", "")
DATA_PATH = os.getenv("DATA_PATH", "")
OWNER_CHAT_ID = int(os.getenv("OWNER_CHAT_ID", "0") or 0)

# ---------------------------------------------------------------------------
# Defaults (STEP 10)
# ---------------------------------------------------------------------------
DEFAULTS: dict[str, Any] = {
    # scanner
    "scanner.min_liquidity_usd": 40_000,
    "scanner.max_top10_pct": 25,
    "scanner.max_h1_change_pct": 80,
    "scanner.poll_s": 60,
    "scanner.min_pool_age_min": 10,
    "scanner.max_wait_min": 60,
    "scanner.runner_h24_pct": 300,
    # auditor
    "auditor.enabled": True,
    "auditor.max_dev_pct": 5,
    "auditor.max_top10_pct": 25,
    "auditor.min_lp_locked_pct": 99,
    "auditor.min_pool_age_min": 10,
    "auditor.max_bundled": 5,
    "auditor.max_delegated_accounts": 10,
    "auditor.retries": 3,
    # analyst
    "analyst.mode": "jev" if TYPESAFE_API_KEY else "rules",
    "analyst.min_alive_6h": 0.70,
    "analyst.min_organic": 0.65,
    "analyst.max_chase": 0.30,
    "analyst.min_score": 70,
    "analyst.timeout_s": 10,
    "analyst.rules.alive_volume_h1": 25_000,
    "analyst.rules.organic_buys_h1": 150,
    "analyst.rules.bundled_penalty": 0.5,
    "analyst.rules.flush_drop_m5_pct": 5,
    "analyst.rules.chase_h1_pct": 80,
    # executor
    "executor.stack_pct": 8,
    "executor.max_pool_pct": 2,
    "executor.min_ticket_usd": 47.50,
    "executor.below_min": "bump",  # or "skip"
    "executor.recheck_liq_drop_pct": 20,
    "executor.recheck_price_up_pct": 15,
    "executor.confirm_window_min": 5,
    # risk
    "risk.poll_s": 15,
    "risk.stop_pct": 6,
    "risk.trail_start_pct": 20,
    "risk.trail_pct": 12,
    "risk.timeout_h": 3,
    "risk.timeout_min_gain_pct": 5,
    "risk.confirm_window_min": 2,
    # desk
    "desk.mode": "PAPER",
    "desk.paper_start_stack": 200,
    "desk.report_time": "08:00",
    "desk.notifier": "telegram",
    "desk.rpc_url": os.getenv("SOLANA_RPC_URL", "") or "https://api.mainnet-beta.solana.com",
    "desk.push_rejects": False,
    "desk.fees_ref_discount": 0.10,
    "desk.fomo_handle": "eroc88347",
}

# Ranges for validation
RANGES: dict[str, tuple[float, float]] = {
    "scanner.min_liquidity_usd": (1_000, 500_000),
    "scanner.max_top10_pct": (5, 50),
    "scanner.max_h1_change_pct": (20, 300),
    "scanner.poll_s": (15, 300),
    "scanner.min_pool_age_min": (1, 120),
    "scanner.max_wait_min": (10, 240),
    "scanner.runner_h24_pct": (50, 1000),
    "auditor.max_dev_pct": (1, 20),
    "auditor.max_top10_pct": (5, 50),
    "auditor.min_lp_locked_pct": (50, 100),
    "auditor.min_pool_age_min": (1, 120),
    "auditor.max_bundled": (1, 30),
    "auditor.max_delegated_accounts": (1, 50),
    "auditor.retries": (1, 10),
    "analyst.min_alive_6h": (0.3, 0.95),
    "analyst.min_organic": (0.3, 0.95),
    "analyst.max_chase": (0.1, 0.7),
    "analyst.min_score": (40, 95),
    "analyst.timeout_s": (5, 60),
    "executor.stack_pct": (1, 25),
    "executor.max_pool_pct": (0.5, 10),
    "executor.min_ticket_usd": (10, 500),
    "executor.recheck_liq_drop_pct": (5, 50),
    "executor.recheck_price_up_pct": (5, 50),
    "executor.confirm_window_min": (1, 30),
    "risk.poll_s": (5, 60),
    "risk.stop_pct": (2, 25),
    "risk.trail_start_pct": (5, 50),
    "risk.trail_pct": (3, 30),
    "risk.timeout_h": (1, 24),
    "risk.timeout_min_gain_pct": (0, 20),
    "risk.confirm_window_min": (1, 15),
    "desk.paper_start_stack": (50, 100_000),
    "desk.fees_ref_discount": (0.0, 0.2),
}

# In-memory live settings (loaded from DB on start)
_settings: dict[str, Any] = dict(DEFAULTS)
_change_log: list[dict] = []

# Agents that can be paused via Telegram
PAUSED: set[str] = set()


def _num(value: Any) -> int | float:
    """12 -> 12, "12.0" -> 12, 12.5 -> 12.5 (never silently truncate)."""
    f = float(value)
    return int(f) if f.is_integer() else f


# Settings that are NOT restored after a restart (desk always boots in PAPER).
NOT_PERSISTED = {"desk.mode"}


def get(key: str, default: Any = None) -> Any:
    return _settings.get(key, DEFAULTS.get(key, default))


def get_float(key: str) -> float:
    return float(get(key))


def get_int(key: str) -> int:
    return int(float(get(key)))


def get_bool(key: str) -> bool:
    v = get(key)
    if isinstance(v, bool):
        return v
    return str(v).lower() in ("1", "true", "yes", "on")


def all_settings() -> dict[str, Any]:
    return dict(_settings)


def set_setting(key: str, value: Any, who: str = "system") -> tuple[bool, str]:
    """Validate and set. Returns (ok, message)."""
    if key not in DEFAULTS and not key.startswith("desk."):
        return False, f"unknown setting: {key}"

    # type coercion
    orig = DEFAULTS.get(key)
    if isinstance(orig, bool):
        value = str(value).lower() in ("1", "true", "yes", "on")
    elif isinstance(orig, int) and not isinstance(orig, bool):
        try:
            value = _num(value)
        except (TypeError, ValueError):
            return False, f"{key} must be a number"
    elif isinstance(orig, float):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return False, f"{key} must be a number"

    if key in RANGES:
        lo, hi = RANGES[key]
        if not (lo <= float(value) <= hi):
            return False, f"{key} out of range [{lo}, {hi}]"

    if key == "executor.below_min" and value not in ("bump", "skip"):
        return False, "executor.below_min must be 'bump' or 'skip'"
    if key == "desk.mode" and value not in ("PAPER", "LIVE"):
        return False, "desk.mode must be PAPER or LIVE"
    if key == "analyst.mode" and value not in ("jev", "rules"):
        return False, "analyst.mode must be jev or rules"

    old = _settings.get(key)
    _settings[key] = value
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "key": key,
        "old": old,
        "new": value,
        "who": who,
    }
    _change_log.append(entry)
    return True, f"{key} {old} -> {value}"


def load_from_db(rows: list[tuple[str, str]]) -> None:
    for key, value in rows:
        if key in DEFAULTS and key not in NOT_PERSISTED:
            orig = DEFAULTS[key]
            if isinstance(orig, bool):
                _settings[key] = value.lower() in ("1", "true", "yes", "on")
            elif isinstance(orig, int) and not isinstance(orig, bool):
                _settings[key] = _num(value)
            elif isinstance(orig, float):
                _settings[key] = float(value)
            else:
                _settings[key] = value


def change_log(limit: int = 50) -> list[dict]:
    return _change_log[-limit:]


# Convenience aliases used by agents
def stop_pct() -> float:
    return get_float("risk.stop_pct")


def trail_pct() -> float:
    return get_float("risk.trail_pct")


def stack_pct() -> float:
    return get_float("executor.stack_pct")


def timeout_h() -> float:
    return get_float("risk.timeout_h")


def mode() -> str:
    return str(get("desk.mode", "PAPER"))


def rpc_url() -> str:
    return str(get("desk.rpc_url"))


def fomo_handle() -> str:
    return str(get("desk.fomo_handle", "eroc88347"))
