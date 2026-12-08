"""Подсказки игроку: сколько монет не хватает и как их быстро получить."""

from __future__ import annotations

from datetime import datetime, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.utils.text import coins, fmt_amount
from bot.utils.time import humanize_delta, now

# Бонус выдаётся раз в сутки. Константа живёт здесь, чтобы выдача бонуса
# и подсказки «когда он будет» не разъезжались.
BONUS_COOLDOWN = timedelta(hours=24)


def bonus_wait(last_bonus_at: datetime | None) -> str | None:
    """Сколько ждать до следующего бонуса. None — можно забирать сейчас."""
    if last_bonus_at is None:
        return None
    elapsed = now() - last_bonus_at
    if elapsed >= BONUS_COOLDOWN:
        return None
    return humanize_delta(BONUS_COOLDOWN - elapsed)


def funds_hint(
    *,
    balance: int,
    required: int,
    last_bonus_at: datetime | None,
    daily_bonus: int,
    in_private: bool,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Объясняет, чего не хватает, и предлагает ближайший способ добрать.

    Возвращает текст и клавиатуру с кнопкой бонуса (если бонус вообще есть).
    """
    missing = max(0, required - balance)
    lines = [
        f"❌ Не хватает <b>{fmt_amount(missing)}</b> 🪙",
        "",
        f"Нужно: {fmt_amount(required)} 🪙 · на балансе: <b>{coins(balance)}</b>",
    ]

    if daily_bonus > 0:
        wait = bonus_wait(last_bonus_at)
        if wait is None:
            lines.append(f"🎁 Бонус уже готов: +{fmt_amount(daily_bonus)} 🪙")
        else:
            lines.append(
                f"🎁 Через {wait} можно забрать бонус +{fmt_amount(daily_bonus)} 🪙"
            )
        if not in_private:
            lines.append("Бонус выдаётся в личке с ботом.")

    markup = None
    if daily_bonus > 0:
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"🎁 Забрать бонус +{fmt_amount(daily_bonus)} 🪙",
                        callback_data="user:bonus",
                    )
                ]
            ]
        )
    return "\n".join(lines), markup
