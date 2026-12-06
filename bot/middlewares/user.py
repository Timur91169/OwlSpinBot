"""Middleware пользователя: автосоздание записи, бан и учёт активности."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import Settings
from bot.database.database import Database
from bot.database.queries import get_or_create_user, touch_last_seen
from bot.services.settings import SettingsService

_SEEN_TTL = 60.0


class UserMiddleware(BaseMiddleware):
    """Гарантирует наличие `data["user"]` и блокирует забаненных."""

    def __init__(
        self, db: Database, config: Settings, settings_service: SettingsService
    ) -> None:
        self._db = db
        self._config = config
        self._settings_service = settings_service
        self._last_seen: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        user, created = await get_or_create_user(
            self._db,
            tg_user.id,
            tg_user.username,
            tg_user.first_name or "",
            self._settings_service.welcome_bonus,
        )

        if not created:
            monotonic_now = time.monotonic()
            last = self._last_seen.get(tg_user.id, 0.0)
            if monotonic_now - last > _SEEN_TTL:
                await touch_last_seen(self._db, tg_user.id)
                self._last_seen[tg_user.id] = monotonic_now

        if user.is_banned and tg_user.id not in self._config.admin_ids:
            await self._notify_banned(event, user.ban_reason)
            return None

        data["user"] = user
        data["is_new_user"] = created
        return await handler(event, data)

    @staticmethod
    async def _notify_banned(event: TelegramObject, reason: str | None) -> None:
        text = "🚫 Вы заблокированы и не можете играть."
        if reason:
            text += f"\nПричина: {reason}"
        if isinstance(event, Message) and event.chat.type == "private":
            await event.answer(text)
        elif isinstance(event, CallbackQuery):
            await event.answer("🚫 Вы заблокированы", show_alert=True)
