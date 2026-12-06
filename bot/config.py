"""Конфигурация приложения.

Все значения читаются из переменных окружения (файл `.env`).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Настройки бота, загружаемые из `.env`."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str = Field(alias="BOT_TOKEN")
    admin_ids: Annotated[list[int], NoDecode] = Field(
        default_factory=list, alias="ADMIN_IDS"
    )

    db_path: Path = Field(default=BASE_DIR / "data" / "bot.db", alias="DB_PATH")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    default_balance: int = Field(default=1000, alias="DEFAULT_BALANCE")
    # Начисляется один раз — только когда игрок впервые запустил бота.
    welcome_bonus: int = Field(default=1_000_000, alias="WELCOME_BONUS")
    daily_bonus: int = Field(default=500, alias="DAILY_BONUS")
    min_bet: int = Field(default=10, alias="MIN_BET")
    # Сколько монет уходит, если ответить на сообщение игрока просто «+».
    tip_amount: int = Field(default=100, alias="TIP_AMOUNT")

    # Как часто бот пишет в лог и в файл data/heartbeat, что он жив.
    # По этому файлу scripts/keep_alive.sh ловит не только падение, но и зависание.
    heartbeat_seconds: int = Field(default=30, alias="HEARTBEAT_SECONDS")

    throttle_rate: int = Field(default=6, alias="THROTTLE_RATE")
    throttle_period: float = Field(default=2.0, alias="THROTTLE_PERIOD")

    @field_validator("bot_token")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        token = value.strip()
        if not token:
            raise ValueError(
                "BOT_TOKEN не заполнен: укажите токен от @BotFather в файле .env"
            )
        if ":" not in token:
            raise ValueError("BOT_TOKEN имеет неверный формат (ожидается 123456:AA...)")
        return token

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _parse_admin_ids(cls, value: object) -> list[int]:
        """Поддерживает формат `1,2` и `1;2` в переменной окружения."""
        if value is None or value == "":
            return []
        if isinstance(value, str):
            parts = value.replace(";", ",").split(",")
            return [int(part.strip()) for part in parts if part.strip()]
        return [int(item) for item in value]  # type: ignore[union-attr]

    @field_validator("db_path", mode="before")
    @classmethod
    def _resolve_db_path(cls, value: object) -> Path:
        path = Path(value)  # type: ignore[arg-type]
        return path if path.is_absolute() else BASE_DIR / path

    @property
    def is_admin_ids_set(self) -> bool:
        return bool(self.admin_ids)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Возвращает единственный экземпляр настроек."""
    return Settings()  # type: ignore[call-arg]
