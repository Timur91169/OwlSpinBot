"""Дуэли 1v1 на монеты."""

from __future__ import annotations

import contextlib
import logging
import random
import re

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import increment_game_stats
from bot.keyboards.games import duel_keyboard
from bot.services.duel import DUEL_FLAVOR, Duel, DuelManager
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.settings import KEY_DUEL, SettingsService
from bot.utils.hints import funds_hint
from bot.utils.text import coins, fmt_amount, mention

logger = logging.getLogger(__name__)

router = Router(name="user:duel")

_STAKE_RE = re.compile(r"^\d{1,19}$")


async def _answer_funds(
    callback: CallbackQuery,
    user: User,
    required: int,
    settings_service: SettingsService,
) -> None:
    """Короткий алерт на кнопке + подробная подсказка сообщением."""
    text, markup = funds_hint(
        balance=user.balance,
        required=required,
        last_bonus_at=user.last_bonus_at,
        daily_bonus=settings_service.daily_bonus,
        in_private=False,
    )
    await callback.answer("Недостаточно монет на ставку", show_alert=True)
    if callback.message:
        with contextlib.suppress(Exception):
            await callback.message.answer(text, reply_markup=markup)


class DuelIntent(BaseFilter):
    """`дуэль`, `дуэль 100`, `/duel 100`."""

    _pattern = re.compile(r"^(?:/duel(?:@\w+)?|дуэль|дуель)(?:\s+(.+))?$", re.IGNORECASE)

    async def __call__(self, message: Message) -> bool | dict[str, str]:
        if not message.text or message.chat.type == "private":
            return False
        match = self._pattern.match(message.text.strip())
        if match is None:
            return False
        return {"duel_arg": (match.group(1) or "").strip()}


@router.message(DuelIntent())
async def create_duel(
    message: Message,
    user: User,
    duel_arg: str,
    duels: DuelManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    if not settings_service.game_enabled(KEY_DUEL):
        await message.reply("⛔️ Дуэли временно отключены.")
        return

    if not duel_arg or not _STAKE_RE.match(duel_arg):
        await message.reply(
            "⚔️ <b>Дуэль 1 на 1</b>\n\n"
            "Формат: <code>дуэль 100</code>\n"
            f"Минимальная ставка: {fmt_amount(settings_service.min_bet)} 🪙 "
            "(максимум не ограничен)"
        )
        return

    stake = int(duel_arg)
    if stake < settings_service.min_bet:
        await message.reply(
            f"❌ Минимальная ставка — {fmt_amount(settings_service.min_bet)} 🪙."
        )
        return
    if user.balance < stake:
        text, markup = funds_hint(
            balance=user.balance,
            required=stake,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=False,
        )
        await message.reply(text, reply_markup=markup)
        return

    try:
        await economy.change_balance(
            user.id, -stake, kind="bet", description=f"Дуэль: ставка {stake}"
        )
    except InsufficientFunds as exc:
        text, markup = funds_hint(
            balance=exc.balance,
            required=exc.required,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=False,
        )
        await message.reply(text, reply_markup=markup)
        return

    duel: Duel | None = None
    try:
        duel = duels.create(
            chat_id=message.chat.id,
            challenger_id=user.id,
            challenger_name=user.first_name or str(user.id),
            stake=stake,
        )
        prompt = await message.reply(
            "⚔️ <b>Вызов на дуэль!</b>\n\n"
            f"{mention(duel.challenger_id, duel.challenger_name)} "
            f"ставит <b>{fmt_amount(stake)}</b> 🪙\n\n"
            "Кто примет вызов? Проигравший отдаёт ставку победителю.",
            reply_markup=duel_keyboard(duel.id),
        )
    except Exception:
        logger.exception("Не удалось создать дуэль для %s", user.id)
        if duel is not None:
            duels.remove(duel.id)
        with contextlib.suppress(Exception):
            await economy.change_balance(
                user.id, stake, kind="refund", description="Дуэль: ставка возвращена"
            )
        await message.reply("⚠️ Не удалось создать дуэль — ставка возвращена.")
        return

    duel.message_id = prompt.message_id


@router.callback_query(F.data.startswith("duel:accept:"))
async def accept_duel(
    callback: CallbackQuery,
    user: User,
    db: Database,
    duels: DuelManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    duel_id = (callback.data or "").split(":", 2)[2]
    duel = duels.get(duel_id)
    if duel is None:
        await callback.answer("⌛️ Дуэль уже недоступна", show_alert=True)
        return
    if duel.challenger_id == user.id:
        await callback.answer("Нельзя принять собственную дуэль", show_alert=True)
        return

    if not settings_service.game_enabled(KEY_DUEL):
        duels.remove(duel_id)
        with contextlib.suppress(Exception):
            await economy.change_balance(
                duel.challenger_id,
                duel.stake,
                kind="refund",
                description="Дуэль: игра отключена",
            )
        if callback.message:
            with contextlib.suppress(Exception):
                await callback.message.edit_text(
                    "⛔️ Дуэли отключены — ставка возвращена."
                )
        await callback.answer("Дуэли отключены", show_alert=True)
        return

    if user.balance < duel.stake:
        await _answer_funds(callback, user, duel.stake, settings_service)
        return

    try:
        await economy.change_balance(
            user.id,
            -duel.stake,
            kind="bet",
            description=f"Дуэль: ставка {duel.stake}",
        )
    except InsufficientFunds as exc:
        await _answer_funds(callback, user, exc.required, settings_service)
        return

    # Убираем вызов из менеджера ровно один раз: если его уже забрал janitor
    # (таймаут) или второй игрок, монеты принимающему не достаются — возвращаем.
    if duels.remove(duel_id) is None:
        with contextlib.suppress(Exception):
            await economy.change_balance(
                user.id,
                duel.stake,
                kind="refund",
                description="Дуэль: ставка возвращена (вызов истёк)",
            )
        await callback.answer("⌛️ Дуэль уже недоступна", show_alert=True)
        return

    challenger_wins = random.random() < 0.5
    winner_id = duel.challenger_id if challenger_wins else user.id
    loser_id = user.id if challenger_wins else duel.challenger_id
    winner_name = duel.challenger_name if challenger_wins else user.first_name or str(user.id)

    pot = duel.stake * 2
    try:
        await economy.change_balance(
            winner_id, pot, kind="game_win", description="Дуэль: победа"
        )
        payout_ok = True
    except Exception:
        payout_ok = False
        logger.exception("Не удалось выплатить выигрыш в дуэли %s", duel.id)

    if not payout_ok:
        for player_id in (duel.challenger_id, user.id):
            with contextlib.suppress(Exception):
                await economy.change_balance(
                    player_id,
                    duel.stake,
                    kind="refund",
                    description="Дуэль: ставка возвращена (ошибка выплаты)",
                )
        if callback.message:
            with contextlib.suppress(Exception):
                await callback.message.edit_text(
                    "⚠️ Не удалось провести дуэль — ставки возвращены."
                )
        await callback.answer("Ставки возвращены", show_alert=True)
        return

    await increment_game_stats(db, winner_id, won=True)
    await increment_game_stats(db, loser_id, won=False)

    text = (
        "⚔️ <b>Дуэль завершена!</b>\n\n"
        f"{mention(duel.challenger_id, duel.challenger_name)} vs "
        f"{mention(user.id, user.first_name or str(user.id))}\n"
        f"Ставка: <b>{fmt_amount(duel.stake)}</b> 🪙\n\n"
        f"🏆 Победитель: {mention(winner_id, winner_name)}\n"
        f"<i>{random.choice(DUEL_FLAVOR)}</i>\n"
        f"💰 Выигрыш: <b>+{fmt_amount(pot)}</b> 🪙"
    )
    if callback.message:
        with contextlib.suppress(Exception):
            await callback.message.edit_text(text)
    await callback.answer("Победа!" if winner_id == user.id else "Поражение")


@router.callback_query(F.data.startswith("duel:cancel:"))
async def cancel_duel(
    callback: CallbackQuery,
    user: User,
    duels: DuelManager,
    economy: EconomyService,
) -> None:
    duel_id = (callback.data or "").split(":", 2)[2]
    duel = duels.get(duel_id)
    if duel is None:
        await callback.answer("⌛️ Дуэль уже недоступна", show_alert=True)
        return
    if duel.challenger_id != user.id:
        await callback.answer("Отменить может только автор вызова", show_alert=True)
        return

    duels.remove(duel_id)
    try:
        balance = await economy.change_balance(
            duel.challenger_id, duel.stake, kind="refund", description="Дуэль отменена"
        )
    except Exception:
        balance = 0

    if callback.message:
        await callback.message.edit_text(
            f"❌ Дуэль отменена. Возвращено <b>{fmt_amount(duel.stake)}</b> 🪙"
            + (f"\n💰 Баланс: <b>{coins(balance)}</b>" if balance else "")
        )
    await callback.answer("Отменено")
