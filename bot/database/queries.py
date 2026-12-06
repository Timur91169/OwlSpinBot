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
    await db.execute(
        """
        INSERT INTO users (id, username, first_name, balance, registered_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (user_id, username, first_name, balance, timestamp, timestamp),
    )
    if balance > 0:
        await add_transaction(
            db,
            user_id=user_id,
            amount=balance,
            kind="start",
            description="Стартовый баланс",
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
        if not promo.active:
            return "inactive", promo, None
        if promo.expired:
            return "expired", promo, None

        used_cursor = await connection.execute(
            "SELECT 1 FROM promocode_uses WHERE code = ? AND user_id = ?",
            (code, user_id),
        )
        already_used = await used_cursor.fetchone()
        await used_cursor.close()
        if already_used is not None:
            return "used", promo, None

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

        # Если лимит активаций исчерпан (или код был одноразовым),
        # промокод удаляется полностью вместе с историей активаций,
        # чтобы не «зависать» в списке и не требовать ручного /delpromo.
        if not promo.unlimited and promo.uses + 1 >= promo.max_uses:
            await connection.execute(
                "DELETE FROM promocode_uses WHERE code = ?", (code,)
            )
            await connection.execute(
                "DELETE FROM promocodes WHERE code = ?", (code,)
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


async def get_admin_logs(
    db: Database, limit: int = 15
) -> list[AdminLog]:
    rows = await db.fetch_all(
        "SELECT * FROM admin_logs ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [AdminLog.from_row(row) for row in rows]
