"""Переиспользуемые фильтры aiogram."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from aiogram.filters import BaseFilter
from aiogram.types import Message, TelegramObject

from bot.config import get_settings

if TYPE_CHECKING:
    from bot.services.settings import SettingsService


def normalize_command(text: str) -> str:
    """`/go@my_bot` -> `/go`, `Рулетка` -> `рулетка`."""
    stripped = text.strip()
    if not stripped:
        return ""
    if stripped.startswith("/"):
        stripped = stripped.split(maxsplit=1)[0]
        stripped = stripped.split("@", maxsplit=1)[0]
    return stripped.lower()


class TextIn(BaseFilter):
    """Совпадение текста сообщения с одним из вариантов (без регистра)."""

    def __init__(self, values: Iterable[str]) -> None:
        self._values = {normalize_command(value) for value in values}

    async def __call__(self, message: Message) -> bool:
        if not message.text:
            return False
        return normalize_command(message.text) in self._values


class IsAdmin(BaseFilter):
    """Админ из ADMIN_IDS или модератор, добавленный через админ-панель."""

    async def __call__(
        self,
        event: TelegramObject,
        settings_service: "SettingsService | None" = None,
    ) -> bool:
        user = getattr(event, "from_user", None)
        if user is None:
            return False
        if user.id in get_settings().admin_ids:
            return True
        return settings_service is not None and settings_service.is_moderator(user.id)


class IsPrivateChat(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.chat.type == "private"


class IsGroupChat(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.chat.type in {"group", "supergroup"}
