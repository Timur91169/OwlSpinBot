"""Общие хендлеры: fallback и обработка ошибок."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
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


# Ошибки Telegram, которые не являются сбоем бота: двойная правка того же
# сообщения, удалённое сообщение, устаревшая кнопка. Пользователю про них
# сообщать не нужно, а в лог они пишутся одной строкой без трейсбека.
EXPECTED_TELEGRAM_ERRORS = (
    "message is not modified",
    "message to edit not found",
    "message can't be edited",
    "message can't be deleted",
    "message to delete not found",
    "query is too old",
    "query id is invalid",
    "message text is empty",
    "there is no text in the message to edit",
)


def _is_expected(error: BaseException) -> bool:
    if isinstance(error, TelegramForbiddenError):
        # Игрок заблокировал бота — это норма, а не сбой.
        return True
    if isinstance(error, TelegramBadRequest):
        text = str(error).lower()
        return any(marker in text for marker in EXPECTED_TELEGRAM_ERRORS)
    return False


@router.errors()
async def error_handler(event: ErrorEvent) -> bool:
    error = event.exception
    if _is_expected(error):
        logger.info("Ожидаемая ошибка Telegram: %s", error)
        return True

    logger.exception("Необработанная ошибка: %s", error, exc_info=error)
    update = event.update
    try:
        if update.message is not None:
            await update.message.answer("⚠️ Что-то пошло не так. Попробуйте ещё раз.")
        elif update.callback_query is not None:
            await update.callback_query.answer(
                "⚠️ Ошибка, попробуйте ещё раз", show_alert=True
            )
    except Exception:  # pragma: no cover
        pass
    return True

