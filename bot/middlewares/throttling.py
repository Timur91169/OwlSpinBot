"""Простой антифлуд: скользящее окно событий на пользователя."""

from __future__ import annotations

import contextlib
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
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
            warned_recently = now - self._warned.get(user.id, 0.0) <= self._period * 3
            if not warned_recently:
                self._warned[user.id] = now
            await self._warn(event, alert=not warned_recently)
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
    async def _warn(event: TelegramObject, *, alert: bool = True) -> None:
        """Сообщает об антифлуде.

        На callback отвечаем всегда — иначе у игрока навсегда остаются
        «крутящиеся часики» на кнопке. Текст показываем не чаще раза в
        3 периода, чтобы не спамить.
        """
        if isinstance(event, Message):
            if alert:
                with contextlib.suppress(TelegramAPIError):
                    await event.reply("⏳ Не так быстро! Подождите пару секунд.")
        elif isinstance(event, CallbackQuery):
            with contextlib.suppress(TelegramAPIError):
                await event.answer("⏳ Не так быстро" if alert else None)
