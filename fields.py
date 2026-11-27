"""
Raw key mapping from STEP 2 samples.
Agents read only through this module. Never guess a key.
A field that cannot be found returns None and the caller must treat it as missing.
"""

from __future__ import annotations
from typing import Any


def _get(d: Any, *path: str | int, default=None):
    cur = d
    for p in path:
        if cur is None:
            return default
        if isinstance(p, int):
            if isinstance(cur, (list, tuple)) and 0 <= p < len(cur):
                cur = cur[p]
            else:
                return default
        elif isinstance(cur, dict):
            cur = cur.get(p, default)
        else:
            return default
    return cur


# ---------------------------------------------------------------------------
# PumpPortal migration message (captured live; structure documented from docs)
# ---------------------------------------------------------------------------
def pumpportal_mint(msg: dict) -> str | None:
    return _get(msg, "mint") or _get(msg, "token") or _get(msg, "address")


def pumpportal_pool(msg: dict) -> str | None:
    return _get(msg, "pool") or _get(msg, "pair") or _get(msg, "bondingCurve")


def pumpportal_signature(msg: dict) -> str | None:
    return _get(msg, "signature") or _get(msg, "tx") or _get(msg, "signature")


def pumpportal_creator(msg: dict) -> str | None:
    return _get(msg, "creator") or _get(msg, "traderPublicKey") or _get(msg, "user")


# ---------------------------------------------------------------------------
# DexScreener /tokens/v1/solana/{mint}
# ---------------------------------------------------------------------------
def dex_pair(data: list | dict) -> dict | None:
    """Return the PumpSwap pair with highest liquidity, or first pair."""
    if isinstance(data, dict):
        data = [data]
    if not data:
        return None
    pumpswap = [p for p in data if _get(p, "dexId") == "pumpswap"]
    candidates = pumpswap or data
    return max(candidates, key=lambda p: float(_get(p, "liquidity", "usd") or 0))


def dex_mint(pair: dict) -> str | None:
    return _get(pair, "baseToken", "address")


def dex_name(pair: dict) -> str | None:
    return _get(pair, "baseToken", "name")


def dex_symbol(pair: dict) -> str | None:
    return _get(pair, "baseToken", "symbol")


def dex_pool(pair: dict) -> str | None:
    return _get(pair, "pairAddress")


def dex_price_usd(pair: dict) -> float | None:
    v = _get(pair, "priceUsd")
    return float(v) if v is not None else None


def dex_liquidity_usd(pair: dict) -> float | None:
    v = _get(pair, "liquidity", "usd")
    return float(v) if v is not None else None


def dex_market_cap(pair: dict) -> float | None:
    v = _get(pair, "marketCap")
    return float(v) if v is not None else None


def dex_volume_m5(pair: dict) -> float | None:
    v = _get(pair, "volume", "m5")
    return float(v) if v is not None else None


def dex_volume_h1(pair: dict) -> float | None:
    v = _get(pair, "volume", "h1")
    return float(v) if v is not None else None


def dex_buys_m5(pair: dict) -> int | None:
    v = _get(pair, "txns", "m5", "buys")
    return int(v) if v is not None else None


def dex_sells_m5(pair: dict) -> int | None:
    v = _get(pair, "txns", "m5", "sells")
    return int(v) if v is not None else None


def dex_buys_h1(pair: dict) -> int | None:
    v = _get(pair, "txns", "h1", "buys")
    return int(v) if v is not None else None


def dex_sells_h1(pair: dict) -> int | None:
    v = _get(pair, "txns", "h1", "sells")
    return int(v) if v is not None else None


def dex_price_change_m5(pair: dict) -> float | None:
    v = _get(pair, "priceChange", "m5")
    return float(v) if v is not None else None


def dex_price_change_h1(pair: dict) -> float | None:
    v = _get(pair, "priceChange", "h1")
    return float(v) if v is not None else None


def dex_price_change_h24(pair: dict) -> float | None:
    v = _get(pair, "priceChange", "h24")
    return float(v) if v is not None else None


def dex_pair_created_at(pair: dict) -> int | None:
    """ms timestamp"""
    v = _get(pair, "pairCreatedAt")
    return int(v) if v is not None else None


# ---------------------------------------------------------------------------
# RugCheck /v1/tokens/{mint}/report
# ---------------------------------------------------------------------------
def rug_creator(report: dict) -> str | None:
    return _get(report, "creator")


def rug_creator_balance(report: dict) -> float | None:
    v = _get(report, "creatorBalance")
    return float(v) if v is not None else None


def rug_mint_authority(report: dict) -> str | None:
    return _get(report, "token", "mintAuthority")


def rug_freeze_authority(report: dict) -> str | None:
    return _get(report, "token", "freezeAuthority")


def rug_supply(report: dict) -> int | None:
    v = _get(report, "token", "supply")
    return int(v) if v is not None else None


def rug_top_holders(report: dict) -> list[dict]:
    return _get(report, "topHolders") or []


def rug_top10_pct(report: dict, exclude_owners: set[str] | None = None) -> float | None:
    holders = rug_top_holders(report)
    if not holders:
        return None
    exclude = exclude_owners or set()
    total = 0.0
    count = 0
    for h in holders:
        owner = _get(h, "owner") or _get(h, "address")
        if owner in exclude:
            continue
        pct = _get(h, "pct")
        if pct is not None:
            total += float(pct)
            count += 1
            if count >= 10:
                break
    return total if count else None


def rug_lp_locked_pct(report: dict, pool: str | None) -> float | None:
    """Find market whose pool matches Scanner's pool and return LP locked/burned %."""
    markets = _get(report, "markets") or _get(report, "market") or []
    if isinstance(markets, dict):
        markets = [markets]
    for m in markets:
        m_pool = _get(m, "pubkey") or _get(m, "pool") or _get(m, "address") or _get(m, "pair")
        if pool and m_pool and m_pool != pool:
            continue
        # common keys seen in RugCheck
        for key in ("lpLockedPct", "lp_locked_pct", "lockedPct", "burnedPct", "lpBurnedPct"):
            v = _get(m, key)
            if v is not None:
                return float(v)
        # nested under lp
        lp = _get(m, "lp")
        if lp:
            for key in ("lpLockedPct", "lockedPct", "burnedPct", "pct", "lp_locked_pct"):
                v = _get(lp, key)
                if v is not None:
                    return float(v)
    return None


# ---------------------------------------------------------------------------
# RugCheck insiders/graph
# ---------------------------------------------------------------------------
def rug_graph_nodes(graph: Any) -> list[dict]:
    if isinstance(graph, list) and graph:
        # sometimes a list of networks
        g = graph[0] if isinstance(graph[0], dict) else graph
    else:
        g = graph
    return _get(g, "nodes") or []


def rug_graph_edges(graph: Any) -> list[dict]:
    if isinstance(graph, list) and graph:
        g = graph[0] if isinstance(graph[0], dict) else graph
    else:
        g = graph
    return _get(g, "edges") or _get(g, "links") or []


def rug_bundled_count(graph: Any) -> int | None:
    """Size of the largest connected component of holders."""
    nodes = rug_graph_nodes(graph)
    edges = rug_graph_edges(graph)
    if not nodes:
        return 0
    if not edges:
        # no edges key or empty → treat as no bundles (or "no data" upstream)
        return 0
    # union-find
    parent = {n["id"]: n["id"] for n in nodes if "id" in n}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for e in edges:
        a = _get(e, "source") or _get(e, "from") or _get(e, "a")
        b = _get(e, "target") or _get(e, "to") or _get(e, "b")
        if a in parent and b in parent:
            union(a, b)

    from collections import Counter
    sizes = Counter(find(n) for n in parent)
    return max(sizes.values()) if sizes else 0


# ---------------------------------------------------------------------------
# Solana RPC jsonParsed
# ---------------------------------------------------------------------------
def rpc_mint_authority(account_info: dict) -> str | None:
    return _get(account_info, "result", "value", "data", "parsed", "info", "mintAuthority")


def rpc_freeze_authority(account_info: dict) -> str | None:
    return _get(account_info, "result", "value", "data", "parsed", "info", "freezeAuthority")


def rpc_supply(account_info: dict) -> int | None:
    v = _get(account_info, "result", "value", "data", "parsed", "info", "supply")
    return int(v) if v is not None else None


def rpc_token_accounts(get_program_accounts_result: dict) -> list[dict]:
    return _get(get_program_accounts_result, "result") or []


def rpc_account_delegate(acc: dict) -> str | None:
    return _get(acc, "account", "data", "parsed", "info", "delegate")


def rpc_account_owner(acc: dict) -> str | None:
    return _get(acc, "account", "data", "parsed", "info", "owner")


def rpc_account_amount(acc: dict) -> int:
    v = _get(acc, "account", "data", "parsed", "info", "tokenAmount", "amount")
    return int(v) if v is not None else 0
