"""Переиспользуемые фильтры aiogram."""

from __future__ import annotations

from collections.abc import Iterable

from aiogram.filters import BaseFilter
from aiogram.types import Message, TelegramObject

from bot.config import get_settings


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
    """Пользователь входит в список админов из конфига."""

    async def __call__(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and user.id in get_settings().admin_ids


class IsPrivateChat(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.chat.type == "private"


class IsGroupChat(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.chat.type in {"group", "supergroup"}
