"""Профиль игрока и таблицы лидеров."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import (
    get_transactions,
    top_users_by_balance,
    top_users_by_wins,
)
from bot.database.queries import get_user
from bot.keyboards.common import profile_keyboard, top_keyboard
from bot.services.settings import SettingsService
from bot.utils.filters import TextIn
from bot.utils.text import coins, escape, fmt_amount, plural, tx_label
from bot.utils.time import format_date, format_dt

router = Router(name="user:profile")

_MEDALS = ("🥇", "🥈", "🥉")


def render_profile(user: User, official_chat: str | None = None) -> str:
    lines = [
        "👤 <b>Профиль</b>",
        "",
        f"🆔 ID: <code>{user.id}</code>",
        f"💰 Баланс: <b>{coins(user.balance)}</b>",
        f"🎮 Игр: {user.games} · 🏆 Побед: {user.wins} · 💀 Поражений: {user.losses}",
        f"📈 Винрейт: {user.winrate:.0f}%",
        f"📅 В игре с {format_date(user.registered_at)}",
    ]
    if official_chat:
        lines.append(f"💬 Официальный чат: {escape(official_chat)}")
    return "\n".join(lines)


def render_top(users: list[User], mode: str) -> str:
    title = "🏆 <b>Топ по балансу</b>" if mode == "balance" else "🏆 <b>Топ по победам</b>"
    if not users:
        return f"{title}\n\nПока пусто — сыграйте первую игру!"

    lines = [title, ""]
    for index, player in enumerate(users, start=1):
        medal = _MEDALS[index - 1] if index <= len(_MEDALS) else f"{index}."
        value = (
            f"{fmt_amount(player.balance)} 🪙"
            if mode == "balance"
            else f"{player.wins} {plural(player.wins, 'победа', 'победы', 'побед')}"
        )
        lines.append(f"{medal} {escape(player.display_name)} — {value}")
    return "\n".join(lines)


@router.message(Command("profile"))
@router.message(TextIn({"профиль", "я", "проф"}))
async def cmd_profile(
    message: Message, user: User, settings_service: SettingsService
) -> None:
    chat = settings_service.official_chat
    await message.answer(
        render_profile(user, chat), reply_markup=profile_keyboard(chat)
    )


@router.message(Command("top"))
@router.message(TextIn({"топ", "лидеры", "top"}))
async def cmd_top(message: Message, db: Database) -> None:
    users = await top_users_by_balance(db, limit=10)
    await message.answer(render_top(users, "balance"), reply_markup=top_keyboard("balance"))


@router.callback_query(F.data.in_({"top:balance", "top:wins"}))
async def cb_top(callback: CallbackQuery, db: Database) -> None:
    mode = "wins" if callback.data and callback.data.endswith("wins") else "balance"
    users = (
        await top_users_by_balance(db, limit=10)
        if mode == "balance"
        else await top_users_by_wins(db, limit=10)
    )
    text = render_top(users, mode)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=top_keyboard(mode))
    await callback.answer()


@router.callback_query(F.data == "user:menu")
async def cb_menu(
    callback: CallbackQuery, user: User, settings_service: SettingsService
) -> None:
    """Кнопка «Назад» из «топа» — возвращает карточку профиля с меню."""
    chat = settings_service.official_chat
    if callback.message:
        await callback.message.edit_text(
            render_profile(user, chat), reply_markup=profile_keyboard(chat)
        )
    await callback.answer()


@router.callback_query(F.data == "user:history")
async def cb_history(callback: CallbackQuery, db: Database, user: User) -> None:
    fresh = await get_user(db, user.id) or user
    transactions = await get_transactions(db, user.id, limit=10)
    if not transactions:
        text = "📜 История пуста."
    else:
        lines = ["📜 <b>Последние транзакции</b>", ""]
        for tx in transactions:
            sign = "+" if tx.amount > 0 else ""
            lines.append(
                f"{format_dt(tx.created_at)} · {tx_label(tx.kind)}: "
                f"<b>{sign}{fmt_amount(tx.amount)}</b>"
            )
        lines.append(f"\n💰 Баланс: <b>{coins(fresh.balance)}</b>")
        text = "\n".join(lines)
    if callback.message:
        await callback.message.answer(text)
    await callback.answer()
