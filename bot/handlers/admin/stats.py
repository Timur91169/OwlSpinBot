"""Статистика бота."""

from __future__ import annotations

from datetime import timedelta

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.queries import (
    active_users_since,
    banned_users_count,
    count_users_created_since,
    total_balance,
    total_games_played,
    total_transactions,
    total_users,
)
from bot.handlers.admin.common import admin_router
from bot.keyboards.admin import back_to_menu_keyboard
from bot.utils.text import fmt_amount, plural
from bot.utils.time import now, to_db

router = admin_router("admin:stats")


async def build_stats(db: Database) -> str:
    day_ago = to_db(now() - timedelta(days=1))
    week_ago = to_db(now() - timedelta(days=7))

    users = await total_users(db)
    new_today = await count_users_created_since(db, day_ago)
    active_day = await active_users_since(db, day_ago)
    active_week = await active_users_since(db, week_ago)
    money = await total_balance(db)
    games = await total_games_played(db)
    banned = await banned_users_count(db)
    transactions = await total_transactions(db)

    return (
        "📊 <b>Статистика бота</b>\n\n"
        f"👥 Всего игроков: <b>{users}</b>\n"
        f"🆕 Новых за сутки: <b>{new_today}</b>\n"
        f"🟢 Активных за 24 ч: <b>{active_day}</b>\n"
        f"📅 Активных за неделю: <b>{active_week}</b>\n"
        f"🚫 Забанено: <b>{banned}</b>\n\n"
        f"💰 Монет в экономике: <b>{fmt_amount(money)}</b> 🪙\n"
        f"🎮 Сыграно игр: <b>{fmt_amount(games)}</b>\n"
        f"🧾 Транзакций: <b>{fmt_amount(transactions)}</b>\n\n"
        f"<i>В среднем на игрока: "
        f"{fmt_amount(money // users if users else 0)} {plural(users, 'монета', 'монеты', 'монет')}</i>"
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    await message.answer(await build_stats(db), reply_markup=back_to_menu_keyboard())


@router.callback_query(F.data == "adm:stats")
async def cb_stats(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            await build_stats(db), reply_markup=back_to_menu_keyboard()
        )
    await callback.answer()
