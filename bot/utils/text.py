"""Форматирование текста для сообщений Telegram."""

from __future__ import annotations

import html

TRANSACTION_LABELS: dict[str, str] = {
    "start": "Стартовый баланс",
    "bonus": "Ежедневный бонус",
    "bet": "Ставка",
    "refund": "Возврат ставки",
    "game_win": "Выигрыш",
    "game_lose": "Проигрыш",
    "transfer_in": "Перевод от игрока",
    "transfer_out": "Перевод игроку",
    "admin_credit": "Начисление админом",
    "admin_debit": "Списание админом",
    "admin_set": "Установка баланса",
    "admin_zero": "Обнуление баланса",
    "promo": "Промокод",
    "tip_in": "Чаевые",
    "tip_out": "Чаевые",
}


def escape(text: str) -> str:
    return html.escape(text, quote=False)


def mention(user_id: int, name: str) -> str:
    """HTML-упоминание пользователя по ID (работает без username)."""
    return f'<a href="tg://user?id={user_id}">{escape(name)}</a>'


def fmt_amount(amount: int) -> str:
    """`1234567` -> `1 234 567`."""
    return f"{amount:,}".replace(",", " ")


def signed_amount(amount: int) -> str:
    prefix = "+" if amount > 0 else ""
    return f"{prefix}{fmt_amount(amount)}"


def coins(amount: int) -> str:
    return f"{fmt_amount(amount)} 🪙"


def tx_label(kind: str) -> str:
    return TRANSACTION_LABELS.get(kind, kind)


def shorten(text: str, limit: int = 64) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plural(number: int, one: str, few: str, many: str) -> str:
    """Русская форма множественного числа."""
    mod10 = number % 10
    mod100 = number % 100
    if mod10 == 1 and mod100 != 11:
        return one
    if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
        return few
    return many
