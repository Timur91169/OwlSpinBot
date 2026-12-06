"""Клавиатуры игр."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.tictactoe import TicTacToeGame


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
