"""Рулетка: разбор ставок, состояние раундов и логика вращения.

Механика: 13 слотов (0–12). 0 — зеро (зелёное), чётные — красные,
нечётные — чёрные. Выплаты: красное/чёрное ×2, число 1–12 ×12, зеро ×13.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum

from bot.utils.validators import parse_positive_int


class BetKind(str, Enum):
    RED = "red"
    BLACK = "black"
    ZERO = "zero"
    NUMBER = "number"
    RANGE = "range"


SLOT_COUNT = 13  # слоты 0–12
STUCK_SPIN_SECONDS = 120.0  # вращение не должно висеть дольше двух минут

RED_NUMBERS: frozenset[int] = frozenset({2, 4, 6, 8, 10, 12})
BLACK_NUMBERS: frozenset[int] = frozenset({1, 3, 5, 7, 9, 11})

COLOR_EMOJI = {"red": "🔴", "black": "⚫️", "green": "🟢"}
COLOR_LABEL = {"red": "красное", "black": "чёрное", "green": "зеро"}


def roulette_color(number: int) -> str:
    if number == 0:
        return "green"
    return "red" if number in RED_NUMBERS else "black"


@dataclass(frozen=True, slots=True)
class BetSpec:
    amount: int
    kind: BetKind
    number: int | None = None
    all_in: bool = False
    low: int | None = None
    high: int | None = None

    @property
    def coverage(self) -> int:
        """Сколько чисел стола покрывает ставка.

        У диапазона границы не входят в ставку: «3-5» покрывает только 4.
        """
        if self.kind is BetKind.RANGE and self.low is not None and self.high is not None:
            return max(0, self.high - self.low - 1)
        return 1

    @property
    def label(self) -> str:
        if self.kind is BetKind.RED:
            return "красное"
        if self.kind is BetKind.BLACK:
            return "чёрное"
        if self.kind is BetKind.ZERO:
            return "зеро"
        if self.kind is BetKind.RANGE:
            return f"диапазон {self.low}–{self.high} (без границ)"
        return f"число {self.number}"

    @property
    def multiplier(self) -> int:
        if self.kind in (BetKind.RED, BetKind.BLACK):
            return 2
        if self.kind is BetKind.ZERO:
            return 13
        if self.kind is BetKind.RANGE:
            return max(1, SLOT_COUNT // self.coverage)
        return 13 if self.number == 0 else 12

    def payout(self, amount: int) -> int:
        """Сумма к выплате при выигрыше (ставка уже списана)."""
        if self.kind is BetKind.RANGE:
            if self.coverage <= 0:
                return 0
            return amount * SLOT_COUNT // self.coverage
        return amount * self.multiplier

    def wins(self, result: int) -> bool:
        if self.kind is BetKind.RED:
            return roulette_color(result) == "red"
        if self.kind is BetKind.BLACK:
            return roulette_color(result) == "black"
        if self.kind is BetKind.ZERO:
            return result == 0
        if self.kind is BetKind.RANGE:
            return (
                self.low is not None
                and self.high is not None
                and self.low < result < self.high
            )
        return self.number == result


@dataclass(slots=True)
class Bet:
    user_id: int
    name: str
    amount: int
    kind: BetKind
    number: int | None = None
    low: int | None = None
    high: int | None = None

    @classmethod
    def from_spec(cls, user_id: int, name: str, spec: BetSpec) -> "Bet":
        return cls(
            user_id=user_id,
            name=name,
            amount=spec.amount,
            kind=spec.kind,
            number=spec.number,
            low=spec.low,
            high=spec.high,
        )

    @property
    def spec(self) -> BetSpec:
        return BetSpec(self.amount, self.kind, self.number, low=self.low, high=self.high)

    @property
    def label(self) -> str:
        return self.spec.label

    @property
    def multiplier(self) -> int:
        return self.spec.multiplier

    def wins(self, result: int) -> bool:
        return self.spec.wins(result)

    def payout(self, result: int) -> int:
        """Выплата по выпавшему числу (0 — ставка проиграла)."""
        return self.spec.payout(self.amount) if self.wins(result) else 0


def bets_to_json(bets: dict[int, list[Bet]]) -> str:
    """Сериализует ставки раунда для хранения в БД (для команды «повторить»)."""
    return json.dumps(
        [
            {
                "user_id": bet.user_id,
                "name": bet.name,
                "amount": bet.amount,
                "kind": bet.kind.value,
                "number": bet.number,
                "low": bet.low,
                "high": bet.high,
            }
            for user_bets in bets.values()
            for bet in user_bets
        ],
        ensure_ascii=False,
    )


def bets_from_json(payload: str) -> dict[int, list[Bet]]:
    """Восстанавливает ставки, сохранённые `bets_to_json`."""
    data = json.loads(payload)
    if not isinstance(data, list):
        raise ValueError("ожидался список ставок")
    bets: dict[int, list[Bet]] = {}
    for item in data:
        bet = Bet(
            user_id=int(item["user_id"]),
            name=str(item["name"]),
            amount=int(item["amount"]),
            kind=BetKind(item["kind"]),
            number=None if item.get("number") is None else int(item["number"]),
            low=None if item.get("low") is None else int(item["low"]),
            high=None if item.get("high") is None else int(item["high"]),
        )
        bets.setdefault(bet.user_id, []).append(bet)
    return bets


# Исход ставки: диапазон «1-12», слово, сокращение или число 0–12.
_TARGET_PATTERN = (
    r"\d{1,2}\s*-\s*\d{1,2}"
    r"|красное|красный|красн|кр|к"
    r"|чёрное|черное|чёрный|черный|чёрн|черн|ч"
    r"|зеро|з"
    r"|0|1[0-2]|[1-9]"
)

_RANGE_RE = re.compile(r"^(\d{1,2})\s*-\s*(\d{1,2})$")

# «100к», «100 к», «100 на красное», «100 7».
_BET_RE = re.compile(
    rf"^(?P<amount>\d{{1,19}})\s*(?:на\s*)?(?P<target>{_TARGET_PATTERN})$",
    re.IGNORECASE,
)

# «ва-банк», «ва-банк к», «ва-банк на чёрное», «all in 7».
_ALL_IN_RE = re.compile(
    rf"^(?:ва[\s\-]?банк|all[\s\-]?in)"
    rf"(?:\s+(?:на\s+)?(?P<target>{_TARGET_PATTERN}))?$",
    re.IGNORECASE,
)

_RED_WORDS = {"красное", "красный", "красн", "кр", "к"}
_BLACK_WORDS = {"чёрное", "черное", "чёрный", "черный", "чёрн", "черн", "ч"}
_ZERO_WORDS = {"зеро", "з", "0"}
DEFAULT_ALL_IN_KIND = BetKind.RED


def _spec_from_target(amount: int, target: str | None, *, all_in: bool) -> BetSpec | None:
    """Собирает BetSpec по исходу; без исхода «ва-банк» идёт на красное."""
    value = (target or "").lower()
    if not value:
        return BetSpec(amount=amount, kind=DEFAULT_ALL_IN_KIND, all_in=all_in)
    if value in _RED_WORDS:
        return BetSpec(amount=amount, kind=BetKind.RED, all_in=all_in)
    if value in _BLACK_WORDS:
        return BetSpec(amount=amount, kind=BetKind.BLACK, all_in=all_in)
    if value in _ZERO_WORDS:
        return BetSpec(amount=amount, kind=BetKind.ZERO, all_in=all_in)
    range_match = _RANGE_RE.match(value)
    if range_match is not None:
        low, high = int(range_match.group(1)), int(range_match.group(2))
        if low > high:
            low, high = high, low
        if high > 12:
            return None
        if low == high:
            kind = BetKind.ZERO if low == 0 else BetKind.NUMBER
            return BetSpec(amount=amount, kind=kind, number=low, all_in=all_in)
        if high - low < 2:
            # Диапазон «3-4»: границы не входят, чисел внутри нет.
            return None
        return BetSpec(
            amount=amount, kind=BetKind.RANGE, all_in=all_in, low=low, high=high
        )
    if value.isdigit() and 0 <= int(value) <= 12:
        number = int(value)
        kind = BetKind.ZERO if number == 0 else BetKind.NUMBER
        return BetSpec(amount=amount, kind=kind, number=number, all_in=all_in)
    return None


def parse_bet(text: str | None, min_bet: int) -> BetSpec | None:
    """Разбирает ставку: `100 на красное`, `100к`, `100 ч`, `100з`, `100 7`,
    `100 1-12` (диапазон чисел), а также `ва-банк [исход]` — вся доступная
    сумма игрока (amount=0).
    """
    if not text:
        return None
    normalized = " ".join(text.strip().lower().split())

    all_in_match = _ALL_IN_RE.match(normalized)
    if all_in_match is not None:
        return _spec_from_target(0, all_in_match.group("target"), all_in=True)

    match = _BET_RE.match(normalized)
    if match is None:
        return None

    amount = parse_positive_int(match.group("amount"))
    if amount is None or amount < min_bet:
        return None
    return _spec_from_target(amount, match.group("target"), all_in=False)


@dataclass(slots=True)
class RouletteRound:
    chat_id: int
    bets: dict[int, list[Bet]] = field(default_factory=dict)
    spinning: bool = False
    created_at: float = field(default_factory=time.monotonic)
    spin_started_at: float | None = None
    settled: bool = False
    round_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    result_sent: bool = False

    @property
    def total_pot(self) -> int:
        return sum(bet.amount for bets in self.bets.values() for bet in bets)

    @property
    def bets_count(self) -> int:
        return sum(len(bets) for bets in self.bets.values())

    def user_bets(self, user_id: int) -> list[Bet]:
        return self.bets.get(user_id, [])

    def add(self, bet: Bet) -> None:
        self.bets.setdefault(bet.user_id, []).append(bet)

    def remove_user(self, user_id: int) -> list[Bet]:
        return self.bets.pop(user_id, [])

    def participants(self) -> list[int]:
        return list(self.bets)


class RouletteManager:
    """In-memory состояние раундов (по чату)."""

    def __init__(self) -> None:
        self._rounds: dict[int, RouletteRound] = {}
        self._last_bets: dict[int, dict[int, list[Bet]]] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def get(self, chat_id: int) -> RouletteRound | None:
        return self._rounds.get(chat_id)

    def start(self, chat_id: int) -> RouletteRound:
        round_ = self._rounds.get(chat_id)
        if round_ is None:
            round_ = RouletteRound(chat_id=chat_id)
            self._rounds[chat_id] = round_
        return round_

    def finish(self, chat_id: int) -> None:
        round_ = self._rounds.pop(chat_id, None)
        if round_ is not None:
            self._last_bets[chat_id] = {
                user_id: list(bets) for user_id, bets in round_.bets.items()
            }

    def remember(self, chat_id: int, bets: dict[int, list[Bet]]) -> None:
        """Кладёт в память ставки прошлого раунда (например, из БД)."""
        self._last_bets[chat_id] = {
            user_id: list(user_bets) for user_id, user_bets in bets.items()
        }

    def last_bets(self, chat_id: int, user_id: int) -> list[Bet]:
        return list(self._last_bets.get(chat_id, {}).get(user_id, []))

    def spin_lock(self, chat_id: int) -> asyncio.Lock:
        return self._locks.setdefault(chat_id, asyncio.Lock())

    def spin_in_progress(self, chat_id: int) -> bool:
        """True — в чате уже идёт вращение (или раунд ещё завершается).

        Нужен, чтобы нельзя было открыть новый раунд поверх незавершённого:
        иначе ставки старого раунда теряли бы связь с результатом.
        """
        round_ = self._rounds.get(chat_id)
        if round_ is not None and round_.spinning:
            return True
        lock = self._locks.get(chat_id)
        return lock is not None and lock.locked()

    def cleanup(
        self, max_idle_seconds: float, *, include_spinning: bool = False
    ) -> list[RouletteRound]:
        """Закрывает зависшие раунды и возвращает их (для возврата ставок).

        Раунд считается зависшим, если он простое дольше `max_idle_seconds`
        либо вращается дольше `STUCK_SPIN_SECONDS`. `include_spinning=True`
        снимает все раунды без учёта таймаутов — используется при остановке бота.
        """
        now = time.monotonic()
        stale = []
        for round_ in self._rounds.values():
            if include_spinning:
                stale.append(round_)
            elif round_.spinning:
                started = round_.spin_started_at or round_.created_at
                if now - started > STUCK_SPIN_SECONDS:
                    stale.append(round_)
            elif now - round_.created_at > max_idle_seconds:
                stale.append(round_)
        for round_ in stale:
            self._rounds.pop(round_.chat_id, None)
        return stale


def spin_wheel() -> int:
    """Равновероятный бросок по 13 слотам (0–12).

    Рулетка содержит 6 красных, 6 чёрных и 1 зелёный (зеро) сектор.
    Равномерный выбор из всех слотов гарантирует, что красный и чёрный
    выпадают с одинаковой вероятностью (по 6/13), без перевеса одной стороны.
    Используется криптографически стойкий генератор, чтобы исключить
    предсказуемость и смещение.
    """
    return secrets.randbelow(SLOT_COUNT)
