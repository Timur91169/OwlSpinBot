"""Валидация и разбор пользовательского ввода."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Ограничение только техническое: значение должно помещаться в SQLite INTEGER.
_MAX_SQLITE_INT = 2**63 - 1
_AMOUNT_RE = re.compile(r"^\d{1,19}$")


def parse_positive_int(raw: str | None) -> int | None:
    """Возвращает положительное целое или None."""
    if raw is None:
        return None
    value = raw.strip().replace(" ", "").replace("_", "")
    if not _AMOUNT_RE.match(value):
        return None
    number = int(value)
    if number <= 0 or number > _MAX_SQLITE_INT:
        return None
    return number


@dataclass(frozen=True, slots=True)
class UserTarget:
    """Цель админ-действия: ID или @username."""

    user_id: int | None = None
    username: str | None = None

    @property
    def is_empty(self) -> bool:
        return self.user_id is None and self.username is None


def parse_user_target(raw: str | None) -> UserTarget | None:
    """Разбирает `123456`, `@nickname` или `nickname`."""
    if not raw:
        return None
    value = raw.strip()
    if value.startswith("@"):
        username = value[1:].strip().lstrip("@").lower()
        return UserTarget(username=username) if username else None
    if value.isdigit():
        return UserTarget(user_id=int(value))
    if re.fullmatch(r"[A-Za-z0-9_]{3,32}", value):
        return UserTarget(username=value.lower())
    return None
