"""Клавиатуры игр."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.tictactoe import TicTacToeGame
from bot.utils.text import fmt_amount


def roulette_panel_keyboard(amounts: list[int]) -> InlineKeyboardMarkup:
    """Пульт рулетки в личке: ставки одного касания + управление раундом."""
    builder = InlineKeyboardBuilder()
    for amount in amounts:
        builder.button(
            text=f"{fmt_amount(amount)} 🔴", callback_data=f"rl:b:red:{amount}"
        )
        builder.button(
            text=f"{fmt_amount(amount)} ⚫️", callback_data=f"rl:b:black:{amount}"
        )
        builder.button(
            text=f"{fmt_amount(amount)} 🟢", callback_data=f"rl:b:zero:{amount}"
        )
    builder.button(text="✖️ Удвоить", callback_data="rl:x2")
    builder.button(text="↩️ Отмена", callback_data="rl:cancel")
    builder.button(text="🎡 КРУТИТЬ", callback_data="rl:spin")
    builder.button(text="🎟 Ставки", callback_data="rl:bets")
    builder.button(text="🔁 Повторить", callback_data="rl:repeat")
    builder.button(text="❓ Правила", callback_data="rl:help")
    builder.adjust(3, 3, 2, 1, 3)
    return builder.as_markup()


def roulette_open_keyboard(*, private: bool) -> InlineKeyboardMarkup:
    """Кнопки подсказки «раунд не открыт» и короткой карточки раунда."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🎡 Открыть раунд" if private else "🎡 Рулетка",
        callback_data="rl:open",
    )
    builder.button(text="❓ Правила", callback_data="rl:help")
    builder.adjust(2 if not private else 1)
    return builder.as_markup()


def duel_keyboard(duel_id: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⚔️ Принять дуэль", callback_data=f"duel:accept:{duel_id}")
    builder.button(text="❌ Отменить", callback_data=f"duel:cancel:{duel_id}")
    builder.adjust(1)
    return builder.as_markup()


def ttt_challenge_keyboard(game_id: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🎮 Принять вызов", callback_data=f"ttt:accept:{game_id}")
    builder.button(text="❌ Отменить", callback_data=f"ttt:cancel:{game_id}")
    builder.adjust(1)
    return builder.as_markup()


def ttt_board_keyboard(game: TicTacToeGame) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for row in range(3):
        buttons: list[InlineKeyboardButton] = []
        for column in range(3):
            index = row * 3 + column
            cell = game.board[index]
            label = "❌" if cell == "X" else "⭕️" if cell == "O" else "•"
            buttons.append(
                InlineKeyboardButton(
                    text=label, callback_data=f"ttt:move:{game.id}:{index}"
                )
            )
        rows.append(buttons)
    return InlineKeyboardMarkup(inline_keyboard=rows)
