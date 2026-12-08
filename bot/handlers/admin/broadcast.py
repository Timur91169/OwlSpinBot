"""Рассылка сообщений игрокам: выбор аудитории и подтверждение."""

from __future__ import annotations

from aiogram import Bot, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.handlers.admin.common import admin_router
from bot.handlers.admin.flows import begin_broadcast, send_broadcast_preview
from bot.keyboards.admin import broadcast_audience_keyboard
from bot.services.audience import SEGMENTS, recipient_ids
from bot.services.broadcast import MAX_TEXT, BroadcastContent, parse_buttons

router = admin_router("admin:broadcast")

AUDIENCE_PROMPT = (
    "📢 <b>Рассылка</b>\n\n"
    "Выберите аудиторию — в скобках получателей без учёта забаненных:\n"
    "Дальше можно отправить текст, фото, видео или GIF, с кнопками или без."
)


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
            AUDIENCE_PROMPT,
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
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    bot: Bot,
) -> None:
    text = (command.args or "").strip()
    if not text:
        await state.clear()
        await message.answer(
            AUDIENCE_PROMPT,
            reply_markup=broadcast_audience_keyboard(await _audience_counts(db)),
        )
        return

    content_text, buttons, error = parse_buttons(text)
    if error:
        await message.answer(f"❌ {error}")
        return

    content = BroadcastContent(text=content_text, buttons=buttons)
    if not content.text:
        await message.answer("❌ Пустой текст рассылки.")
        return
    if len(content.text) > MAX_TEXT:
        await message.answer(
            f"❌ Текст длиннее {MAX_TEXT} символов: сейчас {len(content.text)}."
        )
        return

    await state.clear()
    await send_broadcast_preview(message, bot, state, db, content, "all")
