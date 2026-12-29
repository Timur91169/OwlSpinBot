from __future__ import annotations

import asyncio
import contextlib
import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from aiogram.exceptions import TelegramAPIError

from bot.database.database import Database
from bot.database.queries import (
    add_transaction,
    get_roulette_bets,
    get_roulette_history,
    get_user,
    save_roulette_bets,
    save_roulette_result,
    set_setting,
)
from bot.economy.service import EconomyService
from bot.handlers.user.balance import coins, fmt_amount
from bot.keyboards.games import roulette_open_keyboard, roulette_panel_keyboard
from bot.services.roulette import (
    BetKind,
    BetSpec,
    RouletteManager,
    RouletteRound,
    spin_wheel,
)
from bot.services.settings import SettingsService
from bot.utils.text import TextIn
from bot.utils.time import now

router = Router()

HELP_LINES = (
    " roulette help placeholder "
)

ROUND_CLOSED_TEXT = "Раунд закрыт."

KEY_ROULETTE = "game_roulette"

_DO_WORDS = ("го", "крути", "spin")
_DOUBLE_WORDS = ("удвоить", "x2")
_REPEAT_WORDS = ("повторить", "повтор")
_CANCEL_WORDS = ("отмена", "cancel")

_COOLDOWNS: dict[tuple[int, int], datetime] = {}


def _cooldown_left(chat_id: int, user_id: int, seconds: int) -> float | None:
    key = (chat_id, user_id)
    last = _COOLDOWNS.get(key)
    if last is None:
        return None
    delta = (now() - last).total_seconds()
    if delta >= seconds:
        return None
    return seconds - delta


def _mark_action(chat_id: int, user_id: int) -> None:
    _COOLDOWNS[(chat_id, user_id)] = now()


def _result_emoji(result: int) -> str:
    if result == 0:
        return "💚"
    return "🔴" if result % 2 == 0 else "⚫"


def _history_text(results: list[int]) -> str:
    if not results:
        return ""
    return " ".join(f"{r}{_result_emoji(r)}" for r in results)


def _round_panel_text(round_: RouletteRound, history: list[int]) -> str:
    lines = [
        "Минирулетка",
        "Угадайте число из:",
        "0💚",
        "1🔴 2⚫ 3🔴 4⚫ 5🔴 6⚫",
        "7🔴 8⚫ 9🔴 10⚫ 11🔴 12⚫",
        "Ставки можно текстом:",
        "10 на красное | 5 на 12",
    ]
    if history:
        lines.append(_history_text(history))
    return "\n".join(lines)


async def _show_panel(message: Message, user: User, roulette: RouletteManager, settings_service: SettingsService, db: Database) -> None:
    chat_id = message.chat.id
    round_ = roulette.get(chat_id)
    if round_ is None:
        return
    history = await get_roulette_history(db, chat_id, 10)
    text = _round_panel_text(round_, history)
    amounts = settings_service.roulette_quick_amounts
    markup = roulette_panel_keyboard(amounts)
    with contextlib.suppress(TelegramAPIError):
        await message.answer(text, reply_markup=markup)


def _render_user_bets(round_: RouletteRound) -> str:
    return "Ставки раунда"


async def _send_temp(message: Message, text: str, reply: bool = False) -> None:
    with contextlib.suppress(TelegramAPIError):
        await message.answer(text)


async def _apply_bet(
    *,
    chat_id: int,
    user: User,
    spec: BetSpec,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    in_private: bool,
) -> tuple[bool, str, Any]:
    round_ = roulette.get(chat_id)
    if round_ is None:
        return False, _ROUND_CLOSED_TEXT, roulette_open_keyboard(private=in_private)
    if not settings_service.game_enabled(KEY_ROULETTE):
        return False, "⛔️ Рулетка отключена.", None
    amount = user.balance if spec.all_in else spec.amount
    if amount <= 0:
        return False, "Ставка должна быть больше нуля.", None
    if amount > user.balance:
        return False, "Недостаточно монет.", None
    ok = roulette.place_bet(chat_id, user.id, spec)
    if not ok:
        return False, "Не удалось принять ставку.", None
    await economy.change_balance(user.id, -amount, kind="bet", description="Рулетка")
    return True, "", None


async def open_round(
    message: Message,
    user: User,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database,
) -> None:
    chat_id = message.chat.id
    if roulette.get(chat_id) is not None:
        await _show_panel(message, user, roulette, settings_service, db)
        return
    roulette.open(chat_id)
    await _show_panel(message, user, roulette, settings_service, db)


@router.message(Command("рулетка"))
async def cmd_roulette(
    message: Message,
    user: User,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database,
) -> None:
    await open_round(message, user, roulette, settings_service, db)


async def spin(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    db: Database,
    settings_service: SettingsService,
    skip_cooldown: bool = False,
) -> None:
    chat_id = message.chat.id
    round_ = roulette.get(chat_id)
    if round_ is None:
        await message.answer(_ROUND_CLOSED_TEXT, reply_markup=roulette_open_keyboard(private=message.chat.type == "private"))
        return
    result = spin_wheel()
    text, settled = roulette.settle(chat_id, result)
    for uid, delta in settled.items():
        if delta > 0:
            await economy.change_balance(uid, delta, kind="win", description="Рулетка")
    await _remember_round_bets(db, chat_id, round_)
    await _deliver_result(spinner=None, message=message, text=text, chat_id=chat_id, round_=round_)
    await save_roulette_result(db, chat_id, result)
    await _auto_open_round(message, roulette, settings_service, db)


async def _remember_round_bets(db: Database, chat_id: int, round_: RouletteRound) -> None:
    return None


async def _deliver_result(*, spinner, message, text, chat_id, round_) -> None:
    with contextlib.suppress(TelegramAPIError):
        await message.answer(text)


async def _auto_open_round(message, roulette, settings_service, db) -> None:
    if message.chat.type in ("group", "supergroup"):
        roulette.open(message.chat.id)
        await _show_panel(message, await get_user(db, message.from_user.id) if message.from_user else None, roulette, settings_service, db)


@router.message(TextIn(_DO_WORDS))
async def do_spin(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    db: Database,
    settings_service: SettingsService,
) -> None:
    await spin(message, user, roulette, economy, db, settings_service)


async def cancel_bets(message, user, roulette, economy, settings_service, skip_cooldown=False):
    chat_id = message.chat.id
    round_ = roulette.get(chat_id)
    if round_ is None:
        return
    roulette.cancel_user_bets(chat_id, user.id)


async def double_bets(message, user, roulette, economy, settings_service, skip_cooldown=False):
    chat_id = message.chat.id
    round_ = roulette.get(chat_id)
    if round_ is None:
        return


async def repeat_bets(message, user, roulette, economy, settings_service, db, skip_cooldown=False):
    chat_id = message.chat.id
    round_ = roulette.get(chat_id)
    if round_ is None:
        return


@router.callback_query(F.data.startswith("rl:"))
async def roulette_panel(
    callback: CallbackQuery,
    user: User,
    db: Database,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    message = callback.message
    if message is None:
        await callback.answer()
        return
    if not settings_service.game_enabled(KEY_ROULETTE):
        await callback.answer("⛔️ Рулетка отключена", show_alert=True)
        return
    chat_id = message.chat.id
    action, _, rest = (callback.data or "")[3:].partition(":")
    left = _cooldown_left(chat_id, user.id, settings_service.roulette_cooldown)
    if left is not None:
        await callback.answer(f"⏳ Подождите {math.ceil(left)} с", show_alert=True)
        return
    _mark_action(chat_id, user.id)
    if action == "open":
        await callback.answer()
        await open_round(message, user, roulette, settings_service, db)
        return
    if action == "spin":
        await callback.answer("🎡 Крутим!")
        await spin(message, user, roulette, economy, db, settings_service, skip_cooldown=True)
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "bets":
        round_ = roulette.get(chat_id)
        if round_ is None:
            await callback.answer("Раунд не открыт", show_alert=True)
            return
        await callback.answer()
        await _send_temp(message, _render_user_bets(round_))
        return
    if action == "cancel":
        await callback.answer("↩️ Отменяю")
        await cancel_bets(message, user, roulette, economy, settings_service, skip_cooldown=True)
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "x2":
        await callback.answer("✖️ Удваиваю")
        await double_bets(message, user, roulette, economy, settings_service, skip_cooldown=True)
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "repeat":
        await callback.answer("🔁 Повторяю")
        await repeat_bets(message, user, roulette, economy, settings_service, db, skip_cooldown=True)
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "b":
        parts = rest.split(":")
        spec = None
        if parts and parts[0] == "range":
            try:
                low = int(parts[1]); high = int(parts[2]); amount = int(parts[3])
            except (IndexError, TypeError, ValueError):
                low = high = amount = 0
            if low >= 1 and high <= 12 and low <= high:
                spec = BetSpec(amount=amount, kind=BetKind.RANGE, low=low, high=high)
        else:
            kind = _BET_KINDS.get(parts[0] if parts else "")
            try:
                amount = int(parts[1]) if len(parts) > 1 else 0
            except (TypeError, ValueError):
                kind = None
            if kind is not None:
                spec = BetSpec(amount=amount, kind=kind)
        if spec is None:
            await callback.answer("Кнопка устарела — откройте раунд заново", show_alert=True)
            return
        if roulette.get(chat_id) is None:
            await callback.answer("Сначала откройте раунд", show_alert=True)
            await message.answer(_ROUND_CLOSED_TEXT, reply_markup=roulette_open_keyboard(private=True))
            return
        ok, text, markup = await _apply_bet(chat_id=chat_id, user=user, spec=spec, roulette=roulette, economy=economy, settings_service=settings_service, in_private=message.chat.type == "private")
        if ok:
            await callback.answer(f"✅ {fmt_amount(amount)} на {spec.label}")
            fresh = await get_user(db, user.id) or user
            await _show_panel(message, fresh, roulette, settings_service, db)
            return
        first_line = re.sub(r"<[^>]+>", "", text).splitlines()[0] if text else ""
        await callback.answer(first_line[:190] or "Ставка не принята", show_alert=True)
        if text and markup is not None:
            with contextlib.suppress(TelegramAPIError):
                await message.answer(text, reply_markup=markup)
        elif text:
            await _send_temp(message, text)
        return
    await callback.answer()


@router.callback_query(F.data == "rl:help")
async def cb_rules(callback, user, settings_service):
    message = callback.message
    if message is None:
        await callback.answer()
        return
    left = _cooldown_left(message.chat.id, user.id, settings_service.roulette_cooldown)
    if left is not None:
        await callback.answer(f"⏳ Подождите {math.ceil(left)} с", show_alert=True)
        return
    _mark_action(message.chat.id, user.id)
    await message.answer(HELP_LINES)
    await callback.answer()
