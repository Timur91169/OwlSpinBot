"""Общие хендлеры: fallback и обработка ошибок."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import ErrorEvent, Message

from bot.utils.filters import IsPrivateChat

router = Router(name="common")
logger = logging.getLogger(__name__)

HINT = (
    "Не понял команду 🤔\n\n"
    "Попробуйте: <b>рулетка</b>, <b>профиль</b>, <b>топ</b>, <b>бонус</b>.\n"
    "Полный список: /help"
)


@router.message(IsPrivateChat())
async def unknown_message(message: Message) -> None:
    await message.answer(HINT)


@router.errors()
async def error_handler(event: ErrorEvent) -> bool:
    logger.exception("Необработанная ошибка: %s", event.exception, exc_info=event.exception)
    update = event.update
    try:
        if update.message is not None:
            await update.message.answer("⚠️ Что-то пошло не так. Попробуйте ещё раз.")
        elif update.callback_query is not None:
            await update.callback_query.answer("⚠️ Ошибка, попробуйте ещё раз", show_alert=True)
    except Exception:  # pragma: no cover
        pass
    return True

