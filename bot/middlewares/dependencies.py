"""Middleware, прокидывающий сервисы и БД в хендлеры."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot.config import Settings
from bot.database.database import Database
from bot.services.duel import DuelManager
from bot.services.economy import EconomyService
from bot.services.roulette import RouletteManager
from bot.services.settings import SettingsService
from bot.services.tictactoe import TicTacToeManager


class DependenciesMiddleware(BaseMiddleware):
    """Добавляет в `data` все зависимости приложения."""

    def __init__(
        self,
        *,
        config: Settings,
        db: Database,
        economy: EconomyService,
        settings_service: SettingsService,
        roulette: RouletteManager,
        duels: DuelManager,
        tictactoe: TicTacToeManager,
    ) -> None:
        self._config = config
        self._db = db
        self._economy = economy
        self._settings_service = settings_service
        self._roulette = roulette
        self._duels = duels
        self._tictactoe = tictactoe

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["config"] = self._config
        data["db"] = self._db
        data["economy"] = self._economy
        data["settings_service"] = self._settings_service
        data["roulette"] = self._roulette
        data["duels"] = self._duels
        data["tictactoe"] = self._tictactoe
        return await handler(event, data)
