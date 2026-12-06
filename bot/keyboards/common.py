"""Клавиатуры общего назначения."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.utils.text import fmt_amount


def profile_keyboard(official_chat: str | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🎁 Бонус", callback_data="user:bonus")
    builder.button(text="🏆 Топ", callback_data="top:balance")
    builder.button(text="📜 История", callback_data="user:history")
    builder.adjust(2, 1)
    if official_chat:
        builder.row(InlineKeyboardButton(text="💬 Наш чат", url=official_chat))
    return builder.as_markup()


def promo_activate_keyboard(
    code: str, others: list[tuple[str, int]] | None = None
) -> InlineKeyboardMarkup:
    """Кнопка активации промокода; `others` — остальные доступные коды."""
    builder = InlineKeyboardBuilder()
    builder.button(text="🎁 АКТИВИРОВАТЬ ПРОМОКОД", callback_data=f"promo:act:{code}")
    for extra_code, amount in others or []:
        builder.button(
            text=f"🎁 {extra_code} — {fmt_amount(amount)} 🪙",
            callback_data=f"promo:act:{extra_code}",
        )
    builder.adjust(1)
    return builder.as_markup()


def balance_button_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💰 МОЙ БАЛАНС", callback_data="user:balance")]
        ]
    )


def top_keyboard(mode: str = "balance") -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if mode == "balance":
        builder.button(text="⭐ По победам", callback_data="top:wins")
    else:
        builder.button(text="💰 По балансу", callback_data="top:balance")
    builder.button(text="🔄 Обновить", callback_data=f"top:{mode}")
    builder.button(text="⬅️ Назад", callback_data="user:menu")
    builder.adjust(2, 1)
    return builder.as_markup()


def cancel_keyboard(callback_data: str = "cancel") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data=callback_data)]
        ]
    )


def back_keyboard(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data=callback_data)]]
    )
