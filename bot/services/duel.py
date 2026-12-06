"""Дуэли 1v1: состояние и разрешение исхода."""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass, field

DUEL_FLAVOR = (
    "пуля точнее",
    "удар оказался сильнее",
    "удача на стороне",
    "реакция быстрее",
    "нервы крепче",
)


@dataclass(slots=True)
class Duel:
    id: str
    chat_id: int
    challenger_id: int
    challenger_name: str
    stake: int
    opponent_id: int | None = None
    opponent_name: str | None = None
    message_id: int | None = None
    created_at: float = field(default_factory=time.monotonic)


class DuelManager:
    def __init__(self) -> None:
        self._duels: dict[str, Duel] = {}

    def create(
        self,
        *,
        chat_id: int,
        challenger_id: int,
        challenger_name: str,
        stake: int,
    ) -> Duel:
        duel = Duel(
            id=secrets.token_hex(3),
            chat_id=chat_id,
            challenger_id=challenger_id,
            challenger_name=challenger_name,
            stake=stake,
        )
        self._duels[duel.id] = duel
        return duel

    def get(self, duel_id: str) -> Duel | None:
        return self._duels.get(duel_id)

    def remove(self, duel_id: str) -> Duel | None:
        return self._duels.pop(duel_id, None)

    def cleanup(self, ttl_seconds: float) -> list[Duel]:
        now = time.monotonic()
        stale = [duel for duel in self._duels.values() if now - duel.created_at > ttl_seconds]
        for duel in stale:
            self._duels.pop(duel.id, None)
        return stale


def resolve_duel() -> tuple[int, int, str]:
    """Возвращает (победитель, проигравший, причина)."""
    winner_side = random.randint(0, 1)
    reason = random.choice(DUEL_FLAVOR)
    return winner_side, 1 - winner_side, reason
