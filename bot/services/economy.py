"""Экономика: атомарные операции с балансом и история транзакций."""

from __future__ import annotations

from datetime import timedelta

from bot.database.database import Database
from bot.database.queries import get_user
from bot.database.models import User
from bot.utils.time import now, to_db


class EconomyError(Exception):
    """Базовая ошибка экономических операций."""


class UserNotFound(EconomyError):
    def __init__(self, user_id: int) -> None:
        super().__init__(f"Пользователь {user_id} не найден")
        self.user_id = user_id


class InsufficientFunds(EconomyError):
    def __init__(self, balance: int, required: int) -> None:
        super().__init__("Недостаточно монет")
        self.balance = balance
        self.required = required


class EconomyService:
    """Единая точка изменения баланса — гарантирует запись транзакций."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def get_balance(self, user_id: int) -> int:
        user = await get_user(self._db, user_id)
        if user is None:
            raise UserNotFound(user_id)
        return user.balance

    async def change_balance(
        self,
        user_id: int,
        delta: int,
        *,
        kind: str,
        description: str = "",
        counterparty_id: int | None = None,
    ) -> int:
        """Меняет баланс на `delta` (может быть отрицательным) и пишет транзакцию.

        Отрицательный баланс невозможен: при нехватке средств — `InsufficientFunds`.
        Возвращает новый баланс.
        """
        if delta == 0:
            return await self.get_balance(user_id)

        async with self._db.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE users SET balance = balance + ? WHERE id = ? AND balance + ? >= 0",
                (delta, user_id, delta),
            )
            if cursor.rowcount == 0:
                await cursor.close()
                check = await connection.execute(
                    "SELECT balance FROM users WHERE id = ?", (user_id,)
                )
                row = await check.fetchone()
                await check.close()
                if row is None:
                    raise UserNotFound(user_id)
                raise InsufficientFunds(int(row["balance"]), -delta)

            await cursor.close()
            await connection.execute(
                """
                INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, counterparty_id, delta, kind, description, to_db(now())),
            )
            balance_cursor = await connection.execute(
                "SELECT balance FROM users WHERE id = ?", (user_id,)
            )
            row = await balance_cursor.fetchone()
            await balance_cursor.close()
            return int(row["balance"])

    async def set_balance(
        self, user_id: int, amount: int, *, description: str = ""
    ) -> int:
        """Точно устанавливает баланс. Отрицательные значения запрещены.

        Чтение текущего баланса, запись нового и транзакция делаются в одной
        транзакции БД: иначе между `get_user` и `change_balance` могла пройти
        ставка/бонус, и админ записывал бы не то значение, а в историю — не ту
        разницу.
        """
        if amount < 0:
            raise EconomyError("Баланс не может быть отрицательным")
        timestamp = to_db(now())
        async with self._db.transaction() as connection:
            cursor = await connection.execute(
                "SELECT balance FROM users WHERE id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            await cursor.close()
            if row is None:
                raise UserNotFound(user_id)
            delta = amount - int(row["balance"])
            if delta == 0:
                return amount
            await connection.execute(
                "UPDATE users SET balance = ? WHERE id = ?", (amount, user_id)
            )
            await connection.execute(
                """
                INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
                VALUES (?, NULL, ?, 'admin_set', ?, ?)
                """,
                (user_id, delta, description or "Установка баланса", timestamp),
            )
        return amount

    async def transfer(
        self,
        sender_id: int,
        recipient_id: int,
        amount: int,
        *,
        kind_out: str = "transfer_out",
        kind_in: str = "transfer_in",
        reason: str = "Перевод",
    ) -> tuple[int, int]:
        """Перевод между игроками. Возвращает (баланс отправителя, баланс получателя)."""
        if amount <= 0:
            raise EconomyError("Сумма перевода должна быть положительной")
        if sender_id == recipient_id:
            raise EconomyError("Нельзя перевести монеты самому себе")

        timestamp = to_db(now())
        async with self._db.transaction() as connection:
            sender_cursor = await connection.execute(
                "UPDATE users SET balance = balance - ? WHERE id = ? AND balance >= ?",
                (amount, sender_id, amount),
            )
            if sender_cursor.rowcount == 0:
                await sender_cursor.close()
                row = await (
                    await connection.execute(
                        "SELECT balance FROM users WHERE id = ?", (sender_id,)
                    )
                ).fetchone()
                if row is None:
                    raise UserNotFound(sender_id)
                raise InsufficientFunds(int(row["balance"]), amount)
            await sender_cursor.close()

            recipient_cursor = await connection.execute(
                "UPDATE users SET balance = balance + ? WHERE id = ?",
                (amount, recipient_id),
            )
            if recipient_cursor.rowcount == 0:
                await recipient_cursor.close()
                raise UserNotFound(recipient_id)
            await recipient_cursor.close()

            await connection.executemany(
                """
                INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sender_id,
                        recipient_id,
                        -amount,
                        kind_out,
                        f"{reason} игроку {recipient_id}",
                        timestamp,
                    ),
                    (
                        recipient_id,
                        sender_id,
                        amount,
                        kind_in,
                        f"{reason} от игрока {sender_id}",
                        timestamp,
                    ),
                ],
            )

            sender_row = await (
                await connection.execute(
                    "SELECT balance FROM users WHERE id = ?", (sender_id,)
                )
            ).fetchone()
            recipient_row = await (
                await connection.execute(
                    "SELECT balance FROM users WHERE id = ?", (recipient_id,)
                )
            ).fetchone()

        return int(sender_row["balance"]), int(recipient_row["balance"])

    async def try_claim_bonus(
        self, user_id: int, amount: int, cooldown: timedelta
    ) -> int | None:
        """Атомарно начисляет бонус, если кулдаун с последнего получения истёк.

        Возвращает новый баланс или `None`, если бонус ещё недоступен.
        """
        if amount <= 0:
            raise EconomyError("Сумма бонуса должна быть положительной")
        timestamp = to_db(now())
        cutoff = to_db(now() - cooldown)
        async with self._db.transaction() as connection:
            cursor = await connection.execute(
                """
                UPDATE users
                SET balance = balance + ?, last_bonus_at = ?
                WHERE id = ? AND (last_bonus_at IS NULL OR last_bonus_at <= ?)
                """,
                (amount, timestamp, user_id, cutoff),
            )
            if cursor.rowcount == 0:
                await cursor.close()
                return None
            await cursor.close()
            await connection.execute(
                """
                INSERT INTO transactions (user_id, counterparty_id, amount, kind, description, created_at)
                VALUES (?, NULL, ?, 'bonus', 'Ежедневный бонус', ?)
                """,
                (user_id, amount, timestamp),
            )
            balance_cursor = await connection.execute(
                "SELECT balance FROM users WHERE id = ?", (user_id,)
            )
            row = await balance_cursor.fetchone()
            await balance_cursor.close()
            return int(row["balance"]) if row else None

    async def refresh(self, user: User) -> User:
        """Возвращает актуальную копию пользователя."""
        fresh = await get_user(self._db, user.id)
        return fresh or user
