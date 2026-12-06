"""Журнал админ-действий."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.queries import get_admin_logs
from bot.handlers.admin.common import admin_router
from bot.keyboards.admin import back_to_menu_keyboard
from bot.utils.text import escape
from bot.utils.time import format_dt

router = admin_router("admin:logs")


async def render_logs(db: Database, limit: int = 15) -> str:
    logs = await get_admin_logs(db, limit=limit)
    if not logs:
        return "📜 Журнал пуст."
    lines = [f"📜 <b>Последние {len(logs)} действий</b>", ""]
    for entry in logs:
        lines.append(
            f"{format_dt(entry.created_at)} · <code>{entry.admin_id}</code>\n"
            f"  {escape(entry.action)}"
            + (f" — {escape(entry.details)}" if entry.details else "")
        )
    return "\n".join(lines)


@router.message(Command("adminlogs", "logs"))
async def cmd_logs(message: Message, db: Database) -> None:
    await message.answer(await render_logs(db), reply_markup=back_to_menu_keyboard())


@router.callback_query(F.data == "adm:logs")
async def cb_logs(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            await render_logs(db), reply_markup=back_to_menu_keyboard()
        )
    await callback.answer()
