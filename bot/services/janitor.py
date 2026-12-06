"""Фоновый уборщик: закрывает зависшие игры и возвращает ставки."""

from __future__ import annotations

import asyncio
import contextlib

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from bot.database.database import Database
from bot.services.duel import DuelManager
from bot.services.economy import EconomyService
from bot.services.roulette import RouletteManager
from bot.services.tictactoe import TicTacToeManager
from bot.utils.logger import get_logger

logger = get_logger(__name__)

DUEL_TTL = 300.0  # 5 минут на принятие вызова
GAME_TTL = 900.0  # 15 минут на партию
ROULETTE_TTL = 1800.0  # 30 минут на раунд без вращения


class Janitor:
    """Периодическая очистка in-memory состояния с возвратом ставок."""

    def __init__(
        self,
        *,
        bot: Bot,
        db: Database,
        economy: EconomyService,
        roulette: RouletteManager,
        duels: DuelManager,
        tictactoe: TicTacToeManager,
    ) -> None:
        self._bot = bot
        self._db = db
        self._economy = economy
        self._roulette = roulette
        self._duels = duels
        self._tictactoe = tictactoe

    async def run(self, interval: float = 60.0) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - фоновая задача не должна падать
                logger.exception("Ошибка в janitor")
            await asyncio.sleep(interval)

    async def tick(self) -> None:
        await self._cleanup_duels()
        await self._cleanup_games()
        await self._cleanup_roulette()

    async def release_all(self) -> None:
        """Возвращает все активные ставки — вызывается при остановке бота.

        Иначе после перезапуска in-memory раунды и дуэли исчезают вместе
        со списанными монетами. Сообщения в Telegram при этом не правим:
        сессия уже может быть недоступна.
        """
        await self._cleanup_duels(ttl=0.0, notify=False)
        await self._cleanup_games(ttl=0.0, notify=False)
        # Вращающийся раунд тоже снимаем: иначе незавершённая ставка сгорает.
        await self._cleanup_roulette(ttl=0.0, notify=False, include_spinning=True)
        logger.info("Активные ставки возвращены перед остановкой")

    async def _refund(self, user_id: int, amount: int, reason: str) -> None:
        try:
            await self._economy.change_balance(
                user_id, amount, kind="refund", description=reason
            )
        except Exception:
            logger.exception("Не удалось вернуть ставку пользователю %s", user_id)

    async def _cleanup_duels(self, ttl: float = DUEL_TTL, notify: bool = True) -> None:
        for duel in self._duels.cleanup(ttl):
            await self._refund(duel.challenger_id, duel.stake, "Дуэль истекла")
            if notify and duel.message_id:
                with contextlib.suppress(TelegramAPIError):
                    await self._bot.edit_message_text(
                        chat_id=duel.chat_id,
                        message_id=duel.message_id,
                        text="⌛ <b>Дуэль истекла</b>\nСтавка возвращена.",
                    )

    async def _cleanup_games(self, ttl: float = GAME_TTL, notify: bool = True) -> None:
        for game in self._tictactoe.cleanup(ttl):
            await self._refund(game.player_x, game.stake, "Крестики-нолики: таймаут")
            if game.player_o:
                await self._refund(game.player_o, game.stake, "Крестики-нолики: таймаут")
            if notify and game.message_id:
                with contextlib.suppress(TelegramAPIError):
                    await self._bot.edit_message_text(
                        chat_id=game.chat_id,
                        message_id=game.message_id,
                        text="⌛ <b>Партия отменена по таймауту</b>\nСтавки возвращены.",
                    )

    async def _cleanup_roulette(
        self,
        ttl: float = ROULETTE_TTL,
        notify: bool = True,
        include_spinning: bool = False,
    ) -> None:
        for round_ in self._roulette.cleanup(ttl, include_spinning=include_spinning):
            for bets in round_.bets.values():
                for bet in bets:
                    await self._refund(
                        bet.user_id, bet.amount, "Рулетка: раунд закрыт по таймауту"
                    )
            logger.info("Закрыт зависший раунд рулетки в чате %s", round_.chat_id)
