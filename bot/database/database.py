"""Подключение к SQLite и управление схемой.

Слой намеренно изолирован: методы `execute/fetch_one/fetch_all/transaction`
образуют минимальный интерфейс, который можно реализовать поверх PostgreSQL
(asyncpg + `$1`-плейсхолдеры) без изменения остального кода.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT,
    first_name    TEXT    NOT NULL DEFAULT '',
    balance       INTEGER NOT NULL DEFAULT 0,
    games         INTEGER NOT NULL DEFAULT 0,
    wins          INTEGER NOT NULL DEFAULT 0,
    losses        INTEGER NOT NULL DEFAULT 0,
    registered_at TEXT    NOT NULL,
    last_bonus_at TEXT,
    is_banned     INTEGER NOT NULL DEFAULT 0,
    ban_reason    TEXT,
    last_seen_at  TEXT,
    CHECK (balance >= 0)
);

CREATE INDEX IF NOT EXISTS idx_users_balance ON users(balance DESC);
CREATE INDEX IF NOT EXISTS idx_users_wins ON users(wins DESC);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    counterparty_id INTEGER,
    amount          INTEGER NOT NULL,
    kind            TEXT    NOT NULL,
    description     TEXT    NOT NULL DEFAULT '',
    created_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_user ON transactions(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_created ON transactions(created_at);

CREATE TABLE IF NOT EXISTS bans (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    admin_id   INTEGER NOT NULL,
    reason     TEXT,
    created_at TEXT    NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_bans_user ON bans(user_id);

CREATE TABLE IF NOT EXISTS admin_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id   INTEGER NOT NULL,
    action     TEXT    NOT NULL,
    details    TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_logs_created ON admin_logs(id DESC);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roulette_last_bets (
    chat_id    INTEGER PRIMARY KEY,
    payload    TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS roulette_results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    result     INTEGER NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_roulette_results_chat
    ON roulette_results(chat_id, id DESC);

CREATE TABLE IF NOT EXISTS promocodes (
    code          TEXT    PRIMARY KEY,
    amount        INTEGER NOT NULL,
    max_uses      INTEGER NOT NULL DEFAULT 0,
    uses          INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    created_by    INTEGER,
    created_at    TEXT    NOT NULL,
    expires_at    TEXT,
    photo_file_id TEXT
);

CREATE TABLE IF NOT EXISTS promocode_uses (
    code    TEXT    NOT NULL REFERENCES promocodes(code) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    used_at TEXT    NOT NULL,
    PRIMARY KEY (code, user_id)
);

CREATE INDEX IF NOT EXISTS idx_promocode_uses_user ON promocode_uses(user_id);
"""


class Database:
    """Тонкая асинхронная обёртка над SQLite с единым соединением."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._connection: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._connection

    async def connect(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = await aiosqlite.connect(self._path)
        connection.row_factory = aiosqlite.Row
        await connection.execute("PRAGMA journal_mode=WAL")
        await connection.execute("PRAGMA synchronous=NORMAL")
        await connection.execute("PRAGMA foreign_keys=ON")
        await connection.execute("PRAGMA busy_timeout=5000")
        self._connection = connection
        await connection.executescript(SCHEMA)
        await self._migrate(connection)
        await connection.commit()

    @staticmethod
    async def _migrate(connection: aiosqlite.Connection) -> None:
        """Досоздаёт колонки, которых нет в базе со старой схемой."""
        cursor = await connection.execute("PRAGMA table_info(promocodes)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "expires_at" not in columns:
            await connection.execute("ALTER TABLE promocodes ADD COLUMN expires_at TEXT")
        if "photo_file_id" not in columns:
            await connection.execute(
                "ALTER TABLE promocodes ADD COLUMN photo_file_id TEXT"
            )

        # Таблица истории выпадений рулетки: создаётся для старых баз,
        # где её ещё нет (для новых она уже есть в SCHEMA).
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS roulette_results (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id    INTEGER NOT NULL,
                result     INTEGER NOT NULL,
                created_at TEXT    NOT NULL
            )
            """
        )
        await connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_roulette_results_chat "
            "ON roulette_results(chat_id, id DESC)"
        )

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def execute(
        self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()
    ) -> int:
        """Выполняет запрос и возвращает lastrowid (0, если его нет)."""
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            await self.connection.commit()
            last_id = cursor.lastrowid or 0
            await cursor.close()
            return last_id

    async def execute_many(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        async with self._lock:
            await self.connection.executemany(sql, list(rows))
            await self.connection.commit()

    async def fetch_one(
        self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()
    ) -> aiosqlite.Row | None:
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            row = await cursor.fetchone()
            await cursor.close()
            return row

    async def fetch_all(
        self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()
    ) -> list[aiosqlite.Row]:
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            rows = await cursor.fetchall()
            await cursor.close()
            return list(rows)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Атомарная транзакция. Внутри используйте `connection` напрямую."""
        async with self._lock:
            connection = self.connection
            try:
                yield connection
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
