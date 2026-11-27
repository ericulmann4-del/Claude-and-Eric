"""
Telegram long polling, pushes, buttons, commands (STEP 9).
Owner lock: first /start becomes owner_chat_id.
"""

from __future__ import annotations
import asyncio
import logging
from typing import Any, Callable, Awaitable

import httpx

import config
import links

log = logging.getLogger("telegram")

BASE = f"https://api.telegram.org/bot{config.TG_TOKEN}"


class Notifier:
    def __init__(self):
        self.owner = config.OWNER_CHAT_ID
        self._offset = 0
        self._handlers: dict[str, Callable] = {}

    async def send(self, text: str, buttons: list[list[dict]] | None = None, chat_id: int | None = None) -> bool:
        cid = chat_id or self.owner
        if not cid or not config.TG_TOKEN:
            log.warning("no owner or token – drop message")
            return False
        payload: dict[str, Any] = {"chat_id": cid, "text": text, "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        try:
            async with httpx.AsyncClient() as client:
                r = await client.post(f"{BASE}/sendMessage", json=payload, timeout=15)
                if r.status_code != 200:
                    log.warning("sendMessage %s: %s", r.status_code, r.text[:200])
                    return False
                return True
        except Exception as e:
            log.warning("send error: %s", e)
            return False

    async def _api(self, method: str, **kwargs) -> dict:
        async with httpx.AsyncClient() as client:
            r = await client.post(f"{BASE}/{method}", json=kwargs, timeout=30)
            return r.json()

    async def poll(self, on_command: Callable[[str, str, int], Awaitable[None]]) -> None:
        log.info("Telegram polling started, owner=%s", self.owner)
        while True:
            try:
                data = await self._api("getUpdates", offset=self._offset, timeout=25)
                if not data.get("ok"):
                    await asyncio.sleep(3)
                    continue
                for upd in data.get("result", []):
                    self._offset = upd["update_id"] + 1
                    msg = upd.get("message") or upd.get("callback_query", {}).get("message")
                    cb = upd.get("callback_query")
                    if cb:
                        from_id = cb.get("from", {}).get("id")
                        data_str = cb.get("data", "")
                        if self.owner and from_id != self.owner:
                            continue
                        await on_command(f"callback:{data_str}", "", from_id or 0)
                        continue
                    if not msg:
                        continue
                    chat = msg.get("chat", {})
                    chat_id = chat.get("id")
                    text = (msg.get("text") or "").strip()
                    from_id = msg.get("from", {}).get("id")
                    # owner lock
                    if text.startswith("/start"):
                        if not self.owner:
                            self.owner = chat_id
                            config.OWNER_CHAT_ID = chat_id
                            log.info("owner locked to %s", chat_id)
                            await self.send("You are the owner of Grok Bot. Commands are live.", chat_id=chat_id)
                        elif chat_id != self.owner:
                            continue
                        else:
                            await self.send("Already your desk. Try /status", chat_id=chat_id)
                        continue
                    if self.owner and chat_id != self.owner:
                        continue
                    if text:
                        await on_command(text, text, chat_id)
            except Exception as e:
                log.warning("poll error: %s", e)
                await asyncio.sleep(5)
