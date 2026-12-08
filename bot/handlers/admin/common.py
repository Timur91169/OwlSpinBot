"""Общие утилиты админ-панели."""

from __future__ import annotations

from aiogram import Router
from aiogram.types import Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import add_admin_log, get_user, get_user_by_username
from bot.utils.filters import IsAdmin, IsPrivateChat
from bot.utils.text import coins, escape
from bot.utils.time import format_dt
from bot.utils.validators import parse_user_target


def admin_router(name: str) -> Router:
    """Роутер, доступный только администраторам в личке с ботом.

    В группах админ-панель не работает: иначе карточки игроков, балансы и
    журнал действий видит весь чат, а кнопки панели может нажимать любой
    участник (фильтр `IsAdmin` проверяет нажавшего, но сообщения панели
    всё равно уходят в группу).
    """
    router = Router(name=name)
    router.message.filter(IsAdmin(), IsPrivateChat())
    router.callback_query.filter(IsAdmin())
    return router


async def log_admin(
    db: Database, admin_id: int, action: str, details: str = ""
) -> None:
    await add_admin_log(db, admin_id, action, details)


async def resolve_target(db: Database, raw: str) -> User | None:
    target = parse_user_target(raw)
    if target is None:
        return None
    if target.user_id is not None:
        return await get_user(db, target.user_id)
    if target.username is not None:
        return await get_user_by_username(db, target.username)
    return None


def user_card(user: User) -> str:
    ban_line = (
        f"\n🚫 Забанен: {escape(user.ban_reason or 'без причины')}" if user.is_banned else ""
    )
    return (
        f"👤 <b>Игрок</b> {escape(user.display_name)}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"💰 Баланс: <b>{coins(user.balance)}</b>\n"
        f"🎮 Игр: {user.games} · 🏆 Побед: {user.wins} · 💀 Поражений: {user.losses}\n"
        f"📈 Винрейт: {user.winrate:.0f}%\n"
        f"📅 Регистрация: {format_dt(user.registered_at)}\n"
        f"🕐 Активность: {format_dt(user.last_seen_at)}"
        f"{ban_line}"
    )


def split_command_args(message: Message, count: int = 2) -> list[str]:
    parts = (message.text or "").split(maxsplit=count)
    return parts[1:]


def format_target_summary(user: User | None, fallback: str = "—") -> str:
    if user is None:
        return fallback
    return f"{escape(user.display_name)} (<code>{user.id}</code>)"
