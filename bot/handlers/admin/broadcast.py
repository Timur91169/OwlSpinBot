"""Рассылка сообщений всем игрокам."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.queries import all_user_ids
from bot.handlers.admin.common import admin_router
from bot.handlers.admin.flows import begin_broadcast
from bot.handlers.admin.states import AdminFlow
from bot.keyboards.admin import confirm_keyboard

router = admin_router("admin:broadcast")


@router.callback_query(F.data == "adm:broadcast")
async def cb_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_broadcast(callback, state)


@router.message(Command("broadcast"))
async def cmd_broadcast(
    message: Message, command: CommandObject, state: FSMContext, db: Database
) -> None:
    text = (command.args or "").strip()
    if not text:
        await state.clear()
        await state.set_state(AdminFlow.text)
        await state.update_data(action="broadcast")
        await message.answer(
            "📢 Отправьте текст рассылки (HTML поддерживается):"
        )
        return

    recipients = len(await all_user_ids(db))
    await state.clear()
    await state.set_state(AdminFlow.confirm)
    await state.update_data(action="broadcast", text=text, recipients=recipients)
    await message.answer(
        f"📢 <b>Черновик рассылки</b>\n\n{text}\n\n"
        f"Получателей: <b>{recipients}</b>\n\nОтправить?",
        reply_markup=confirm_keyboard(),
    )
