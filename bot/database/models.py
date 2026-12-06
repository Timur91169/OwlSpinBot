"""Модели данных (dataclass-представления строк БД)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from bot.utils.text import escape
from bot.utils.time import now, parse_dt


@dataclass(slots=True)
class User:
    id: int
    username: str | None
    first_name: str
    balance: int
    games: int
    wins: int
    losses: int
    registered_at: datetime
    last_bonus_at: datetime | None
    is_banned: bool
    ban_reason: str | None
    last_seen_at: datetime | None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "User":
        return cls(
            id=int(row["id"]),
            username=row["username"],
            first_name=row["first_name"] or "",
            balance=int(row["balance"]),
            games=int(row["games"]),
            wins=int(row["wins"]),
            losses=int(row["losses"]),
            registered_at=parse_dt(row["registered_at"]) or datetime.min,
            last_bonus_at=parse_dt(row["last_bonus_at"]),
            is_banned=bool(row["is_banned"]),
            ban_reason=row["ban_reason"],
            last_seen_at=parse_dt(row["last_seen_at"]),
        )

    @property
    def display_name(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.first_name or str(self.id)

    @property
    def mention(self) -> str:
        return f'<a href="tg://user?id={self.id}">{escape(self.first_name or str(self.id))}</a>'

    @property
    def winrate(self) -> float:
        total = self.wins + self.losses
        return (self.wins / total * 100) if total else 0.0


@dataclass(slots=True)
class Transaction:
    id: int
    user_id: int
    counterparty_id: int | None
    amount: int
    kind: str
    description: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Transaction":
        return cls(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            counterparty_id=row["counterparty_id"],
            amount=int(row["amount"]),
            kind=row["kind"],
            description=row["description"] or "",
            created_at=parse_dt(row["created_at"]) or datetime.min,
        )


@dataclass(slots=True)
class PromoCode:
    code: str
    amount: int
    max_uses: int
    uses: int
    active: bool
    created_at: datetime
    expires_at: datetime | None = None
    photo_file_id: str | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "PromoCode":
        return cls(
            code=str(row["code"]),
            amount=int(row["amount"]),
            max_uses=int(row["max_uses"]),
            uses=int(row["uses"]),
            active=bool(row["active"]),
            created_at=parse_dt(row["created_at"]) or datetime.min,
            expires_at=parse_dt(row["expires_at"]),
            photo_file_id=row["photo_file_id"],
        )

    @property
    def unlimited(self) -> bool:
        return self.max_uses <= 0

    @property
    def uses_left(self) -> int | None:
        return None if self.unlimited else max(0, self.max_uses - self.uses)

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= now()


@dataclass(slots=True)
class AdminLog:
    id: int
    admin_id: int
    action: str
    details: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "AdminLog":
        return cls(
            id=int(row["id"]),
            admin_id=int(row["admin_id"]),
            action=row["action"],
            details=row["details"] or "",
            created_at=parse_dt(row["created_at"]) or datetime.min,
        )
