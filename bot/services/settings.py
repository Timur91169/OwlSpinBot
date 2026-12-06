"""Настройки, изменяемые из админки (хранятся в БД, кэшируются в памяти)."""

from __future__ import annotations

from bot.config import Settings
from bot.database.database import Database
from bot.database.queries import get_all_settings, set_setting

KEY_DAILY_BONUS = "daily_bonus"
KEY_WELCOME_BONUS = "welcome_bonus"
KEY_MIN_BET = "min_bet"
KEY_ROULETTE = "roulette_enabled"
KEY_DUEL = "duel_enabled"
KEY_TICTACTOE = "tictactoe_enabled"

ALLOWED_GAMES = (KEY_ROULETTE, KEY_DUEL, KEY_TICTACTOE)


class SettingsService:
    """Runtime-настройки: значения из БД перекрывают значения из `.env`."""

    def __init__(self, db: Database, config: Settings) -> None:
        self._db = db
        self._config = config
        self._cache: dict[str, str] = {}

    def _defaults(self) -> dict[str, str]:
        return {
            KEY_DAILY_BONUS: str(self._config.daily_bonus),
            KEY_WELCOME_BONUS: str(self._config.welcome_bonus),
            KEY_MIN_BET: str(self._config.min_bet),
            KEY_ROULETTE: "1",
            KEY_DUEL: "1",
            KEY_TICTACTOE: "1",
        }

    async def load(self) -> None:
        self._cache = self._defaults()
        self._cache.update(await get_all_settings(self._db))

    def get_int(self, key: str) -> int:
        return int(self._cache.get(key, "0"))

    def get_bool(self, key: str) -> bool:
        return self._cache.get(key, "0") == "1"

    async def set(self, key: str, value: str | int | bool) -> None:
        normalized = str(int(value)) if isinstance(value, bool) else str(value)
        await set_setting(self._db, key, normalized)
        self._cache[key] = normalized

    @property
    def daily_bonus(self) -> int:
        return self.get_int(KEY_DAILY_BONUS)

    @property
    def welcome_bonus(self) -> int:
        """Стартовый баланс новичка: начисляется только при первом запуске."""
        return self.get_int(KEY_WELCOME_BONUS)

    @property
    def min_bet(self) -> int:
        return self.get_int(KEY_MIN_BET)

    def game_enabled(self, key: str) -> bool:
        return self.get_bool(key)
