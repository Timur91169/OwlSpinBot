"""Простой антифлуд: скользящее окно событий на пользователя."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import Settings


class ThrottlingMiddleware(BaseMiddleware):
    """Не более `rate` событий за `period` секунд; лишние молча отбрасываются."""

    def __init__(self, config: Settings) -> None:
        self._rate = max(1, config.throttle_rate)
        self._period = max(0.1, config.throttle_period)
        self._admin_ids = set(config.admin_ids)
        self._hits: dict[int, deque[float]] = defaultdict(deque)
        self._warned: dict[int, float] = {}
        self._last_cleanup = time.monotonic()

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None or user.id in self._admin_ids:
            return await handler(event, data)

        now = time.monotonic()
        self._maybe_cleanup(now)

        window = self._hits[user.id]
        while window and now - window[0] > self._period:
            window.popleft()

        if len(window) >= self._rate:
            if now - self._warned.get(user.id, 0.0) > self._period * 3:
                self._warned[user.id] = now
                await self._warn(event)
            return None

        window.append(now)
        return await handler(event, data)

    def _maybe_cleanup(self, now: float) -> None:
        if now - self._last_cleanup < 300:
            return
        self._last_cleanup = now
        stale = [uid for uid, window in self._hits.items() if not window]
        for uid in stale:
            self._hits.pop(uid, None)

    @staticmethod
    async def _warn(event: TelegramObject) -> None:
        if isinstance(event, Message):
            await event.reply("⏳ Не так быстро! Подождите пару секунд.")
        elif isinstance(event, CallbackQuery):
            await event.answer("⏳ Не так быстро", show_alert=False)
