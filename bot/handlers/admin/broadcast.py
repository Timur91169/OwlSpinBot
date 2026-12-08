"""Рассылка сообщений игрокам: выбор аудитории и подтверждение."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.handlers.admin.common import admin_router
from bot.handlers.admin.flows import begin_broadcast
from bot.handlers.admin.states import AdminFlow
from bot.keyboards.admin import broadcast_audience_keyboard, confirm_keyboard
from bot.services.audience import SEGMENTS, recipient_ids, segment_title

router = admin_router("admin:broadcast")


async def _audience_counts(db: Database) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key in SEGMENTS:
        counts[key] = len(await recipient_ids(db, key))
    return counts


@router.callback_query(F.data == "adm:broadcast")
async def cb_broadcast(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            "📢 <b>Рассылка</b>\n\n"
            "Выберите аудиторию — в скобках получателей без учёта забаненных:",
            reply_markup=broadcast_audience_keyboard(await _audience_counts(db)),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:bc:"))
async def cb_audience(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    segment = (callback.data or "").split("adm:bc:", 1)[-1]
    if segment not in SEGMENTS:
        await callback.answer("Неизвестная аудитория", show_alert=True)
        return
    await begin_broadcast(callback, state, segment)


@router.message(Command("broadcast"))
async def cmd_broadcast(
    message: Message, command: CommandObject, state: FSMContext, db: Database
) -> None:
    text = (command.args or "").strip()
    if not text:
        await state.clear()
        await message.answer(
            "📢 <b>Рассылка</b>\n\n"
            "Выберите аудиторию — в скобках получателей без учёта забаненных:",
            reply_markup=broadcast_audience_keyboard(await _audience_counts(db)),
        )
        return

    recipients = len(await recipient_ids(db, "all"))
    await state.clear()
    await state.set_state(AdminFlow.confirm)
    await state.update_data(
        action="broadcast", text=text, recipients=recipients, segment="all"
    )
    await message.answer(
        f"📢 <b>Черновик рассылки</b>\n\n{text}\n\n"
        f"👥 Аудитория: <b>{segment_title('all')}</b>\n"
        f"Получателей: <b>{recipients}</b>\n\nОтправить?",
        reply_markup=confirm_keyboard(),
    )
