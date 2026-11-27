"""
Queues: scanner -> auditor -> analyst -> executor -> risk
Agents talk only through bus.py and db.
"""

from __future__ import annotations
import asyncio
from typing import Any

scanner_out: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
auditor_out: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
analyst_out: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
executor_out: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
risk_out: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

# Global event for graceful shutdown
shutdown_event = asyncio.Event()


async def put_scanner(item: dict) -> None:
    await scanner_out.put(item)


async def get_scanner() -> dict:
    return await scanner_out.get()


async def put_auditor(item: dict) -> None:
    await auditor_out.put(item)


async def get_auditor() -> dict:
    return await auditor_out.get()


async def put_analyst(item: dict) -> None:
    await analyst_out.put(item)


async def get_analyst() -> dict:
    return await analyst_out.get()


async def put_executor(item: dict) -> None:
    await executor_out.put(item)


async def get_executor() -> dict:
    return await executor_out.get()


async def put_risk(item: dict) -> None:
    await risk_out.put(item)


async def get_risk() -> dict:
    return await risk_out.get()
