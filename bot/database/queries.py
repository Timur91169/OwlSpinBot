"""Все SQL-запросы приложения собраны здесь.

Функции принимают `Database` и возвращают модели из `models.py`.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from bot.database.database import Database
from bot.database.models import AdminLog, PromoCode, Transaction, User
from bot.utils.time import now, to_db


# --------------------------------------------------------------------------- #
# Пользователи
# --------------------------------------------------------------------------- #
async def get_user(db: Database, user_id: int) -> User | None:
    row = await db.fetch_one("SELECT * FROM users WHERE id = ?", (user_id,))
    return User.from_row(row) if row else None


async def get_user_by_username(db: Database, username: str) -> User | None:
    row = await db.fetch_one(
        "SELECT * FROM users WHERE LOWER(username) = ?", (username.lstrip("@").lower(),)
    )
    return User.from_row(row) if row else None


async def find_user(db: Database, raw: str) -> User | None:
    """Ищет игрока по ID, @username или имени из профиля.

    Имя ищется только при однозначном совпадении: двух игроков с одинаковым
    именем нельзя различить, поэтому возвращаем `None`.
    """
    value = (raw or "").strip()
    if not value:
        return None
    if value.lstrip("-").isdigit():
        return await get_user(db, int(value))

    username = value.lstrip("@")
    found = await get_user_by_username(db, username)
    if found is not None:
        return found

    # SQLite умеет LOWER() только для латиницы, поэтому кириллические имена
    # сравниваем в Python.
    rows = await db.fetch_all("SELECT id, first_name FROM users")
    wanted = username.lower()
    matches = [
        int(row["id"])
        for row in rows
        if (row["first_name"] or "").strip().lower() == wanted
    ]
    if len(matches) != 1:
        return None
    return await get_user(db, matches[0])


async def create_user(
    db: Database,
    user_id: int,
    username: str | None,
    first_name: str,
    balance: int,
) -> User:
    timestamp = to_db(now())
    async with db.transaction() as connection:
        cursor = await connection.execute(
            """
            INSERT INTO users (id, username, first_name, balance, registered_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (user_id, username, first_name, balance, timestamp, timestamp),
        )
        inserted = cursor.rowcount == 1
        await cursor.close()
        # Транзакцию «Стартовый баланс» пишем только при реальной вставке:
        # при гонке двух апдейтов (или повторном /start) второй INSERT ничего
        # не вставляет, и бонус не должен попасть в историю дважды.
        if inserted and balance > 0:
            await connection.execute(
                """
                INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
                VALUES (?, NULL, ?, 'start', 'Стартовый баланс', ?)
                """,
                (user_id, balance, timestamp),
            )
    user = await get_user(db, user_id)
    if user is None:  # pragma: no cover - защита от гонок
        raise RuntimeError(f"Не удалось создать пользователя {user_id}")
    return user


async def get_or_create_user(
    db: Database,
    user_id: int,
    username: str | None,
    first_name: str,
    default_balance: int,
) -> tuple[User, bool]:
    """Возвращает пользователя и признак `только что создан`."""
    user = await get_user(db, user_id)
    if user is None:
        created = await create_user(db, user_id, username, first_name, default_balance)
        return created, True
    if user.username != username or user.first_name != first_name:
        await db.execute(
            "UPDATE users SET username = ?, first_name = ? WHERE id = ?",
            (username, first_name, user_id),
        )
        user.username = username
        user.first_name = first_name
    return user, False


async def touch_last_seen(db: Database, user_id: int) -> None:
    await db.execute(
        "UPDATE users SET last_seen_at = ? WHERE id = ?", (to_db(now()), user_id)
    )


async def increment_game_stats(
    db: Database, user_id: int, *, won: bool, draw: bool = False
) -> None:
    if draw:
        await db.execute("UPDATE users SET games = games + 1 WHERE id = ?", (user_id,))
        return
    if won:
        await db.execute(
            "UPDATE users SET games = games + 1, wins = wins + 1 WHERE id = ?",
            (user_id,),
        )
    else:
        await db.execute(
            "UPDATE users SET games = games + 1, losses = losses + 1 WHERE id = ?",
            (user_id,),
        )


async def set_ban(
    db: Database,
    user_id: int,
    *,
    banned: bool,
    admin_id: int,
    reason: str | None = None,
) -> None:
    await db.execute(
        "UPDATE users SET is_banned = ?, ban_reason = ? WHERE id = ?",
        (int(banned), reason if banned else None, user_id),
    )
    if banned:
        await db.execute(
            "INSERT INTO bans (user_id, admin_id, reason, created_at, active) VALUES (?, ?, ?, ?, 1)",
            (user_id, admin_id, reason, to_db(now())),
        )
    else:
        await db.execute(
            "UPDATE bans SET active = 0 WHERE user_id = ? AND active = 1", (user_id,)
        )


async def total_users(db: Database) -> int:
    row = await db.fetch_one("SELECT COUNT(*) AS c FROM users")
    return int(row["c"]) if row else 0


async def count_users_created_since(db: Database, since_iso: str) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS c FROM users WHERE registered_at >= ?", (since_iso,)
    )
    return int(row["c"]) if row else 0


async def active_users_since(db: Database, since_iso: str) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS c FROM users WHERE last_seen_at >= ?", (since_iso,)
    )
    return int(row["c"]) if row else 0


async def total_balance(db: Database) -> int:
    row = await db.fetch_one("SELECT COALESCE(SUM(balance), 0) AS s FROM users")
    return int(row["s"]) if row else 0


async def total_games_played(db: Database) -> int:
    row = await db.fetch_one("SELECT COALESCE(SUM(games), 0) AS s FROM users")
    return int(row["s"]) if row else 0


async def banned_users_count(db: Database) -> int:
    row = await db.fetch_one("SELECT COUNT(*) AS c FROM users WHERE is_banned = 1")
    return int(row["c"]) if row else 0


async def top_users_by_balance(db: Database, limit: int = 10) -> list[User]:
    rows = await db.fetch_all(
        "SELECT * FROM users WHERE is_banned = 0 ORDER BY balance DESC, id ASC LIMIT ?",
        (limit,),
    )
    return [User.from_row(row) for row in rows]


async def top_users_by_wins(db: Database, limit: int = 10) -> list[User]:
    rows = await db.fetch_all(
        """
        SELECT * FROM users
        WHERE is_banned = 0 AND wins > 0
        ORDER BY wins DESC, losses ASC, balance DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [User.from_row(row) for row in rows]


async def latest_users(db: Database, limit: int = 10) -> list[User]:
    rows = await db.fetch_all(
        "SELECT * FROM users ORDER BY registered_at DESC, id DESC LIMIT ?", (limit,)
    )
    return [User.from_row(row) for row in rows]


async def all_user_ids(db: Database) -> list[int]:
    rows = await db.fetch_all("SELECT id FROM users WHERE is_banned = 0")
    return [int(row["id"]) for row in rows]


async def user_ids_active_since(db: Database, since_iso: str) -> list[int]:
    """ID незабаненных игроков, заходивших начиная с `since_iso`."""
    rows = await db.fetch_all(
        "SELECT id FROM users WHERE is_banned = 0 AND last_seen_at >= ?",
        (since_iso,),
    )
    return [int(row["id"]) for row in rows]


async def user_ids_sleeping_since(db: Database, before_iso: str) -> list[int]:
    """ID незабаненных игроков, не заходивших с `before_iso` (или ни разу)."""
    rows = await db.fetch_all(
        """
        SELECT id FROM users
        WHERE is_banned = 0
          AND (last_seen_at IS NULL OR last_seen_at < ?)
        """,
        (before_iso,),
    )
    return [int(row["id"]) for row in rows]


async def user_ids_registered_since(db: Database, since_iso: str) -> list[int]:
    """ID незабаненных игроков, зарегистрированных начиная с `since_iso`."""
    rows = await db.fetch_all(
        "SELECT id FROM users WHERE is_banned = 0 AND registered_at >= ?",
        (since_iso,),
    )
    return [int(row["id"]) for row in rows]


async def list_users(
    db: Database, offset: int = 0, limit: int = 10
) -> tuple[list[User], int]:
    """Страница игроков по убыванию баланса и общее количество."""
    total = await total_users(db)
    rows = await db.fetch_all(
        "SELECT * FROM users ORDER BY balance DESC, id ASC LIMIT ? OFFSET ?",
        (limit, max(0, offset)),
    )
    return [User.from_row(row) for row in rows], total


async def search_users(
    db: Database, query: str, offset: int = 0, limit: int = 10
) -> tuple[list[User], int]:
    """Поиск по ID, @username или имени без учёта регистра (в том числе кириллицы).

    SQLite не умеет LOWER() для кириллицы, поэтому имя фильтруется в Python,
    а из базы берутся только лёгкие колонки — схема БД не меняется.
    """
    needle = (query or "").strip().lstrip("@").casefold()
    if not needle:
        return await list_users(db, offset, limit)

    rows = await db.fetch_all(
        "SELECT id, username, first_name FROM users ORDER BY balance DESC, id ASC"
    )
    matched = [
        int(row["id"])
        for row in rows
        if needle in str(row["id"])
        or needle in (row["username"] or "").casefold()
        or needle in (row["first_name"] or "").casefold()
    ]

    page_ids = matched[max(0, offset) : max(0, offset) + limit]
    if not page_ids:
        return [], len(matched)

    placeholders = ",".join("?" for _ in page_ids)
    full_rows = await db.fetch_all(
        f"SELECT * FROM users WHERE id IN ({placeholders})", tuple(page_ids)
    )
    by_id = {int(row["id"]): User.from_row(row) for row in full_rows}
    return [by_id[user_id] for user_id in page_ids if user_id in by_id], len(matched)


# --------------------------------------------------------------------------- #
# Транзакции
# --------------------------------------------------------------------------- #
async def add_transaction(
    db: Database,
    *,
    user_id: int,
    amount: int,
    kind: str,
    description: str = "",
    counterparty_id: int | None = None,
) -> None:
    await db.execute(
        """
        INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, counterparty_id, amount, kind, description, to_db(now())),
    )


async def get_transactions(
    db: Database, user_id: int, limit: int = 10
) -> list[Transaction]:
    rows = await db.fetch_all(
        "SELECT * FROM transactions WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    )
    return [Transaction.from_row(row) for row in rows]


async def total_transactions(db: Database) -> int:
    row = await db.fetch_one("SELECT COUNT(*) AS c FROM transactions")
    return int(row["c"]) if row else 0


async def transaction_totals_since(
    db: Database, since_iso: str
) -> dict[str, tuple[int, int]]:
    """Суммы и количество транзакций по видам начиная с `since_iso`."""
    rows = await db.fetch_all(
        """
        SELECT kind, COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE created_at >= ?
        GROUP BY kind
        """,
        (since_iso,),
    )
    return {
        str(row["kind"]): (int(row["count"]), int(row["total"])) for row in rows
    }


async def players_in_games_since(db: Database, since_iso: str) -> int:
    """Сколько разных игроков делали ставки начиная с `since_iso`."""
    row = await db.fetch_one(
        """
        SELECT COUNT(DISTINCT user_id) AS c FROM transactions
        WHERE kind = 'bet' AND created_at >= ?
        """,
        (since_iso,),
    )
    return int(row["c"]) if row else 0


async def game_stakes_since(
    db: Database, since_iso: str
) -> list[tuple[str, int, int]]:
    """Ставки по играм за период: (игра, количество, сумма ставок).

    Тип игры берётся из описания транзакции: схема БД не меняется, а все
    ставки пишутся с префиксом игры («Рулетка: …», «Дуэль: …», «Крестики-нолики: …»).
    """
    rows = await db.fetch_all(
        """
        SELECT
            CASE
                WHEN description LIKE 'Рулетка:%' THEN 'Рулетка'
                WHEN description LIKE 'Дуэль:%' THEN 'Дуэль'
                WHEN description LIKE 'Крестики-нолики:%' THEN 'Крестики-нолики'
                ELSE 'Другое'
            END AS game,
            COUNT(*) AS bets,
            COALESCE(SUM(-amount), 0) AS staked
        FROM transactions
        WHERE kind = 'bet' AND created_at >= ?
        GROUP BY game
        ORDER BY staked DESC
        """,
        (since_iso,),
    )
    return [
        (str(row["game"]), int(row["bets"]), int(row["staked"])) for row in rows
    ]


# --------------------------------------------------------------------------- #
# Настройки
# --------------------------------------------------------------------------- #
async def get_all_settings(db: Database) -> dict[str, str]:
    rows = await db.fetch_all("SELECT key, value FROM settings")
    return {row["key"]: row["value"] for row in rows}


async def set_setting(db: Database, key: str, value: str) -> None:
    await db.execute(
        """
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


# --------------------------------------------------------------------------- #
# Последние ставки рулетки (для «повторить» после перезапуска бота)
# --------------------------------------------------------------------------- #
async def save_roulette_bets(db: Database, chat_id: int, payload: str) -> None:
    await db.execute(
        """
        INSERT INTO roulette_last_bets (chat_id, payload, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(chat_id) DO UPDATE SET
            payload = excluded.payload,
            updated_at = excluded.updated_at
        """,
        (chat_id, payload, to_db(now())),
    )


async def get_roulette_bets(db: Database, chat_id: int) -> str | None:
    row = await db.fetch_one(
        "SELECT payload FROM roulette_last_bets WHERE chat_id = ?", (chat_id,)
    )
    return str(row["payload"]) if row else None


# --------------------------------------------------------------------------- #
# История выпадений рулетки (последние результаты по чату)
# --------------------------------------------------------------------------- #
async def save_roulette_result(db: Database, chat_id: int, result: int) -> None:
    """Записывает выпавшее число в историю чата."""
    await db.execute(
        "INSERT INTO roulette_results (chat_id, result, created_at) VALUES (?, ?, ?)",
        (chat_id, result, to_db(now())),
    )


async def get_roulette_history(db: Database, chat_id: int, limit: int = 10) -> list[int]:
    """Последние `limit` результатов по чату, от старых к новым."""
    rows = await db.fetch_all(
        """
        SELECT result FROM (
            SELECT result, id FROM roulette_results
            WHERE chat_id = ? ORDER BY id DESC LIMIT ?
        ) ORDER BY id ASC
        """,
        (chat_id, limit),
    )
    return [int(row["result"]) for row in rows]


# --------------------------------------------------------------------------- #
# Промокоды
# --------------------------------------------------------------------------- #
async def create_promocode(
    db: Database,
    *,
    code: str,
    amount: int,
    max_uses: int,
    created_by: int | None = None,
) -> bool:
    """Создаёт промокод. `False` — такой код уже существует."""
    try:
        await db.execute(
            """
            INSERT INTO promocodes (code, amount, max_uses, uses, active, created_by, created_at)
            VALUES (?, ?, ?, 0, 1, ?, ?)
            """,
            (code, amount, max_uses, created_by, to_db(now())),
        )
    except sqlite3.IntegrityError:
        return False
    return True


async def get_promocode(db: Database, code: str) -> PromoCode | None:
    row = await db.fetch_one("SELECT * FROM promocodes WHERE code = ?", (code,))
    return PromoCode.from_row(row) if row else None


async def list_promocodes(db: Database, limit: int = 10) -> list[PromoCode]:
    rows = await db.fetch_all(
        "SELECT * FROM promocodes ORDER BY created_at DESC, code ASC LIMIT ?", (limit,)
    )
    return [PromoCode.from_row(row) for row in rows]


async def deactivate_promocode(db: Database, code: str) -> bool:
    """Выключает промокод. `False` — кода нет."""
    row = await db.fetch_one("SELECT 1 AS ok FROM promocodes WHERE code = ?", (code,))
    if row is None:
        return False
    await db.execute("UPDATE promocodes SET active = 0 WHERE code = ?", (code,))
    return True


async def delete_promocode(db: Database, code: str) -> bool:
    """Полностью удаляет промокод и историю его активаций. `False` — кода нет."""
    row = await db.fetch_one("SELECT 1 AS ok FROM promocodes WHERE code = ?", (code,))
    if row is None:
        return False
    await db.execute("DELETE FROM promocode_uses WHERE code = ?", (code,))
    await db.execute("DELETE FROM promocodes WHERE code = ?", (code,))
    return True


async def available_promocodes(db: Database, limit: int = 5) -> list[PromoCode]:
    """Опубликованные коды, которые ещё можно активировать (новые первыми)."""
    rows = await db.fetch_all(
        """
        SELECT * FROM promocodes
        WHERE active = 1
          AND (max_uses <= 0 OR uses < max_uses)
          AND (expires_at IS NULL OR expires_at > ?)
        ORDER BY created_at DESC, code ASC
        LIMIT ?
        """,
        (to_db(now()), limit),
    )
    return [PromoCode.from_row(row) for row in rows]


async def set_promocode_photo(db: Database, code: str, file_id: str) -> bool:
    """Прикрепляет фото к промокоду. `False` — кода нет."""
    row = await db.fetch_one("SELECT 1 AS ok FROM promocodes WHERE code = ?", (code,))
    if row is None:
        return False
    await db.execute(
        "UPDATE promocodes SET photo_file_id = ? WHERE code = ?", (file_id, code)
    )
    return True


async def set_promocode_expiry(
    db: Database, code: str, expires_at: datetime | None
) -> bool:
    """Ставит (или снимает при `None`) срок действия промокода."""
    row = await db.fetch_one("SELECT 1 AS ok FROM promocodes WHERE code = ?", (code,))
    if row is None:
        return False
    await db.execute(
        "UPDATE promocodes SET expires_at = ? WHERE code = ?",
        (to_db(expires_at) if expires_at is not None else None, code),
    )
    return True


async def claim_promocode(
    db: Database, code: str, user_id: int
) -> tuple[str, PromoCode | None, int | None]:
    """Проверяет и активирует промокод одной транзакцией.

    Внутри одной транзакции: проверки, уникальная запись активации,
    инкремент счётчика, начисление монет и запись в историю. Поэтому
    лимит нельзя превысить параллельными нажатиями, а монеты не начислятся
    без отметки об активации (и наоборот).

    Статусы: `ok`, `not_found`, `inactive`, `expired`, `used`, `exhausted`,
    `no_user`. Возвращает статус, промокод и новый баланс.
    """
    timestamp = to_db(now())
    async with db.transaction() as connection:
        cursor = await connection.execute(
            "SELECT * FROM promocodes WHERE code = ?", (code,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return "not_found", None, None

        promo = PromoCode.from_row(row)
        # Сначала проверяем личную активацию: иначе игрок, который уже
        # активировал код (в том числе когда лимит исчерпался и код
        # выключился), получал бы неверное «код больше недоступен».
        used_cursor = await connection.execute(
            "SELECT 1 FROM promocode_uses WHERE code = ? AND user_id = ?",
            (code, user_id),
        )
        already_used = await used_cursor.fetchone()
        await used_cursor.close()
        if already_used is not None:
            return "used", promo, None

        if not promo.active:
            return "inactive", promo, None
        if promo.expired:
            return "expired", promo, None

        if not promo.unlimited and promo.uses >= promo.max_uses:
            return "exhausted", promo, None

        try:
            await connection.execute(
                "INSERT INTO promocode_uses (code, user_id, used_at) VALUES (?, ?, ?)",
                (code, user_id, timestamp),
            )
        except sqlite3.IntegrityError:
            await connection.rollback()
            return "used", promo, None

        await connection.execute(
            "UPDATE promocodes SET uses = uses + 1 WHERE code = ?", (code,)
        )

        # Лимит активаций исчерпан — код выключается, но остаётся в базе
        # вместе с историей активаций. Удалять его нельзя: игрок должен
        # видеть «вы уже активировали», а админ — историю. Если нужно убрать
        # код совсем, для этого есть /delpromo.
        if not promo.unlimited and promo.uses + 1 >= promo.max_uses:
            await connection.execute(
                "UPDATE promocodes SET active = 0 WHERE code = ?", (code,)
            )

        updated = await connection.execute(
            "UPDATE users SET balance = balance + ? WHERE id = ?",
            (promo.amount, user_id),
        )
        if updated.rowcount == 0:
            await updated.close()
            await connection.rollback()
            return "no_user", promo, None
        await updated.close()

        await connection.execute(
            """
            INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
            VALUES (?, NULL, ?, 'promo', ?, ?)
            """,
            (user_id, promo.amount, f"Промокод {promo.code}", timestamp),
        )

        balance_cursor = await connection.execute(
            "SELECT balance FROM users WHERE id = ?", (user_id,)
        )
        balance_row = await balance_cursor.fetchone()
        await balance_cursor.close()

    return "ok", promo, int(balance_row["balance"]) if balance_row else None


# --------------------------------------------------------------------------- #
# Админ-логи
# --------------------------------------------------------------------------- #
async def add_admin_log(
    db: Database, admin_id: int, action: str, details: str = ""
) -> None:
    await db.execute(
        "INSERT INTO admin_logs (admin_id, action, details, created_at) VALUES (?, ?, ?, ?)",
        (admin_id, action, details, to_db(now())),
    )


async def get_admin_logs(db: Database, limit: int = 15) -> list[AdminLog]:
    rows = await db.fetch_all(
        "SELECT * FROM admin_logs ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [AdminLog.from_row(row) for row in rows]
