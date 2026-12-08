"""Настройки, изменяемые из админки (хранятся в БД, кэшируются в памяти)."""

from __future__ import annotations

from bot.config import Settings
from bot.database.database import Database
from bot.database.queries import get_all_settings, set_setting

KEY_DAILY_BONUS = "daily_bonus"
KEY_WELCOME_BONUS = "welcome_bonus"
KEY_MIN_BET = "min_bet"
KEY_TIP = "tip_amount"
KEY_OFFICIAL_CHAT = "official_chat"
KEY_ROULETTE = "roulette_enabled"
KEY_DUEL = "duel_enabled"
KEY_TICTACTOE = "tictactoe_enabled"
KEY_ROULETTE_COOLDOWN = "roulette_cooldown"
# ID модераторов через запятую: им доступна админ-панель, но они не в ADMIN_IDS.
KEY_MODERATORS = "moderator_ids"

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
            KEY_TIP: str(self._config.tip_amount),
            KEY_OFFICIAL_CHAT: "",
            KEY_ROULETTE: "1",
            KEY_DUEL: "1",
            KEY_TICTACTOE: "1",
            KEY_ROULETTE_COOLDOWN: "5",
            KEY_MODERATORS: "",
        }

    async def load(self) -> None:
        self._cache = self._defaults()
        self._cache.update(await get_all_settings(self._db))

    def get_int(self, key: str) -> int:
        return int(self._cache.get(key, "0"))

    def get_str(self, key: str) -> str:
        return self._cache.get(key, "")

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

    @property
    def tip_amount(self) -> int:
        """Сколько монет уходит при ответе на сообщение игрока «+»."""
        return self.get_int(KEY_TIP)

    @property
    def official_chat(self) -> str | None:
        """Ссылка на официальный чат бота (если админ её задал)."""
        return self.get_str(KEY_OFFICIAL_CHAT) or None

    def game_enabled(self, key: str) -> bool:
        return self.get_bool(key)

    @property
    def roulette_cooldown(self) -> int:
        """Пауза между действиями в рулетке в секундах (0 — без паузы)."""
        try:
            return max(0, int(self._cache.get(KEY_ROULETTE_COOLDOWN, "5")))
        except ValueError:
            return 5

    @property
    def moderator_ids(self) -> set[int]:
        """Модераторы, добавленные из админки."""
        raw = self.get_str(KEY_MODERATORS)
        result: set[int] = set()
        for part in raw.replace(";", ",").split(","):
            part = part.strip()
            if part.lstrip("-").isdigit():
                result.add(int(part))
        return result

    def is_moderator(self, user_id: int) -> bool:
        return user_id in self.moderator_ids

    async def add_moderator(self, user_id: int) -> bool:
        """True — добавлен, False — уже был модератором."""
        ids = self.moderator_ids
        if user_id in ids:
            return False
        ids.add(user_id)
        await self.set(KEY_MODERATORS, ",".join(str(item) for item in sorted(ids)))
        return True

    async def remove_moderator(self, user_id: int) -> bool:
        """True — убран, False — его не было в списке."""
        ids = self.moderator_ids
        if user_id not in ids:
            return False
        ids.discard(user_id)
        await self.set(KEY_MODERATORS, ",".join(str(item) for item in sorted(ids)))
        return True
