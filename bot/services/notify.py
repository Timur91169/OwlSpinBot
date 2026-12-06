"""Личные уведомления игрокам.

Бот пишет игроку в личку; если он заблокировал бота или не начинал диалог,
уведомление просто не доставляется и это не должно ломать основной сценарий.
"""

from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

logger = logging.getLogger(__name__)


async def notify_user(bot: Bot, user_id: int, text: str) -> bool:
    """Отправляет личное сообщение. `False` — доставить не удалось."""
    try:
        await bot.send_message(user_id, text, disable_web_page_preview=True)
    except TelegramAPIError as error:
        logger.info("Не удалось уведомить %s: %s", user_id, error)
        return False
    return True
