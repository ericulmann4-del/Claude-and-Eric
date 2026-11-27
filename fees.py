"""
FOMO fee model for PAPER PnL (STEP 11).
FOMO on Solana:
  $5 to $47.50  -> 2% of the ticket
  $47.50 to $190 -> flat 0.95
  above $190    -> 0.50%
Each side, then minus fees_ref_discount (10% off through the ref).
Gas = 0 (FOMO pays it).
"""

from __future__ import annotations
from config import get_float


def fee_for_side(ticket_usd: float) -> float:
    if ticket_usd < 5:
        return 0.0
    if ticket_usd <= 47.50:
        raw = ticket_usd * 0.02
    elif ticket_usd <= 190:
        raw = 0.95
    else:
        raw = ticket_usd * 0.005
    discount = get_float("desk.fees_ref_discount")
    return raw * (1.0 - discount)


def round_trip_fees(entry_usd: float, exit_usd: float | None = None) -> float:
    """Total fees for open + close. If exit_usd is None, use entry size for both."""
    exit_size = exit_usd if exit_usd is not None else entry_usd
    return fee_for_side(entry_usd) + fee_for_side(exit_size)
