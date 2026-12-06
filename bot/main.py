"""Точка входа: сборка приложения и запуск polling."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from bot.config import Settings, get_settings
from bot.database.database import Database
from bot.handlers.admin import ADMIN_ROUTERS
from bot.handlers.common import router as common_router
from bot.handlers.user.balance import router as balance_router
from bot.handlers.user.games.duel import router as duel_router
from bot.handlers.user.games.roulette import router as roulette_router
from bot.handlers.user.games.tictactoe import router as tictactoe_router
from bot.handlers.user.profile import router as profile_router
from bot.handlers.user.start import router as start_router
from bot.middlewares.dependencies import DependenciesMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware
from bot.middlewares.user import UserMiddleware
from bot.services.duel import DuelManager
from bot.services.economy import EconomyService
from bot.services.janitor import Janitor
from bot.services.roulette import RouletteManager
from bot.services.settings import SettingsService
from bot.services.tictactoe import TicTacToeManager
from bot.utils.logger import setup_logging

logger = logging.getLogger(__name__)

COMMANDS = (
    BotCommand(command="start", description="Регистрация и меню"),
    BotCommand(command="profile", description="Профиль игрока"),
    BotCommand(command="balance", description="Баланс"),
    BotCommand(command="bonus", description="Ежедневный бонус"),
    BotCommand(command="roulette", description="Открыть раунд рулетки"),
    BotCommand(command="top", description="Топ игроков"),
    BotCommand(command="history", description="История транзакций"),
    BotCommand(command="transfer", description="Перевод монет"),
    BotCommand(command="promo", description="Активировать промокод"),
    BotCommand(command="help", description="Справка"),
)


def build_dispatcher(
    settings: Settings,
    db: Database,
    economy: EconomyService,
    settings_service: SettingsService,
    roulette: RouletteManager,
    duels: DuelManager,
    tictactoe: TicTacToeManager,
) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())

    dependencies = DependenciesMiddleware(
        config=settings,
        db=db,
        economy=economy,
        settings_service=settings_service,
        roulette=roulette,
        duels=duels,
        tictactoe=tictactoe,
    )
    throttling = ThrottlingMiddleware(settings)
    user_middleware = UserMiddleware(db, settings, settings_service)

    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(throttling)
        observer.outer_middleware(dependencies)
        observer.outer_middleware(user_middleware)

    dp.include_routers(
        *ADMIN_ROUTERS,
        start_router,
        profile_router,
        balance_router,
        roulette_router,
        duel_router,
        tictactoe_router,
        common_router,
    )
    return dp


async def _heartbeat(bot: Bot, interval: int, path: Path) -> None:
    """Пишет в лог и в файл, что бот жив, и раз в 10 тактов проверяет Telegram.

    Сам heartbeat не спасает от убийства процесса — он нужен, чтобы супервизор
    (scripts/keep_alive.sh / Docker) отличал живой бот от зависшего.
    """
    started = time.monotonic()
    ticks = 0
    while True:
        await asyncio.sleep(interval)
        ticks += 1
        uptime = int(time.monotonic() - started)
        with contextlib.suppress(OSError):
            path.write_text(datetime.now(timezone.utc).isoformat(timespec="seconds"))

        if ticks % 10 == 0:
            try:
                await asyncio.wait_for(bot.get_me(), timeout=20)
            except Exception as exc:  # noqa: BLE001 — нужен любой сбой сети
                logger.warning(
                    "💓 аптайм %s с, Telegram не ответил: %s", uptime, exc
                )
                continue
            logger.info("💓 бот жив: аптайм %s с, Telegram на связи", uptime)
        else:
            logger.info("💓 бот жив: аптайм %s с", uptime)


async def _notify_startup(bot: Bot, settings: Settings, username: str | None) -> None:
    """Пишет админам о запуске — заодно это алерт о падении и перезапуске.

    Сообщение приходит при каждом старте процесса: после `restart: always`,
    после перезапуска супервизором и после ручного `docker compose restart`.
    """
    if not settings.admin_ids:
        return
    now = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M")
    text = (
        "✅ <b>Бот запущен</b>\n"
        f"@{username or '?'} · {now} UTC\n"
        f"Сервер: <code>{socket.gethostname()}</code>"
    )
    for admin_id in settings.admin_ids:
        with contextlib.suppress(TelegramAPIError):
            await bot.send_message(admin_id, text)


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)

    if not settings.admin_ids:
        logger.warning("ADMIN_IDS пуст — админ-панель будет недоступна")

    db = Database(settings.db_path)
    await db.connect()
    logger.info("База данных: %s", db.path)

    settings_service = SettingsService(db, settings)
    await settings_service.load()

    economy = EconomyService(db)
    roulette = RouletteManager()
    duels = DuelManager()
    tictactoe = TicTacToeManager()

    # Запас по таймаутам: на медленной сети дефолтные 60 секунд рвут long polling
    # и бот «зависает» до перезапуска.
    session = AiohttpSession()
    session.timeout = 90
    bot = Bot(
        token=settings.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher(
        settings, db, economy, settings_service, roulette, duels, tictactoe
    )

    janitor = Janitor(
        bot=bot,
        db=db,
        economy=economy,
        roulette=roulette,
        duels=duels,
        tictactoe=tictactoe,
    )
    janitor_task = asyncio.create_task(janitor.run())
    heartbeat_task = asyncio.create_task(
        _heartbeat(
            bot,
            max(1, settings.heartbeat_seconds),
            Path(settings.db_path).parent / "heartbeat",
        )
    )

    try:
        with contextlib.suppress(Exception):
            await bot.set_my_commands(list(COMMANDS))
        me = await bot.get_me()
        logger.info("Бот запущен: @%s", me.username)
        await _notify_startup(bot, settings, me.username)
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            polling_timeout=30,
            close_bot_session=False,
        )
    finally:
        heartbeat_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await heartbeat_task
        janitor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await janitor_task
        # Ставки в памяти не должны сгорать при остановке/перезапуске.
        with contextlib.suppress(Exception):
            await janitor.release_all()
        await bot.session.close()
        await db.close()
        logger.info("Бот остановлен")


def run_forever() -> None:
    """Держит бота живым без внешнего супервизора: падение — перезапуск."""
    while True:
        try:
            asyncio.run(main())
        except (KeyboardInterrupt, SystemExit):
            logger.info("Завершение по сигналу")
            return
        except Exception:
            logger.exception("Бот упал, перезапуск через 10 секунд")
            time.sleep(10)
            continue
        return


if __name__ == "__main__":
    run_forever()
