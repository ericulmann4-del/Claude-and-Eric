"""
THE ONLY place FOMO URLs are built.
Every Buy / Sell button, push, Activity row, Coin screen and report link comes from here.

Referral: Er42773 by default. Override with FOMO_REF=<code> in .env (empty FOMO_REF= disables it).
"""

from __future__ import annotations
import logging
import os
from urllib.parse import urlencode

log = logging.getLogger("links")

CHAIN_ID = {
    "solana": 1399811149,
    "robinhood": 4663,
    "base": 8453,
    "bnb": 56,
}

DEFAULT_REF = "Er42773"  # Eric's own FOMO referral code
REF = os.getenv("FOMO_REF", DEFAULT_REF).strip()

SIGNUP_URL = f"https://fomo.family/r/{REF}" if REF else "https://fomo.family"


def _query(params: dict) -> str:
    if REF:
        params["r"] = REF
    params["source"] = "share_link"
    return urlencode(params)


def coin_url(address: str, chain: str = "solana") -> str:
    if chain not in CHAIN_ID:
        log.warning("unknown chain %s for address %s – returning SIGNUP_URL", chain, address)
        return SIGNUP_URL
    return "https://fomo.family/coin?" + _query({"address": address, "chainId": CHAIN_ID[chain]})


def profile_url(handle: str) -> str:
    h = (handle or "").lstrip("@")
    return f"https://fomo.family/profile/{h}?" + _query({})
