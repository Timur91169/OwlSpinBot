"""Баланс, ежедневный бонус, переводы и история."""

from __future__ import annotations

from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import get_transactions, get_user, get_user_by_username
from bot.keyboards.common import profile_keyboard
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.settings import SettingsService
from bot.utils.filters import TextIn
from bot.utils.text import coins, fmt_amount, tx_label
from bot.utils.time import format_dt, humanize_delta, now
from bot.utils.validators import parse_positive_int, parse_user_target

router = Router(name="user:balance")

BONUS_COOLDOWN = timedelta(hours=24)


async def render_history(db: Database, user_id: int, limit: int = 10) -> str:
    transactions = await get_transactions(db, user_id, limit=limit)
    if not transactions:
        return "📜 История пуста."
    lines = ["📜 <b>Последние транзакции</b>", ""]
    for tx in transactions:
        sign = "+" if tx.amount > 0 else ""
        lines.append(
            f"{format_dt(tx.created_at)} · {tx_label(tx.kind)}: "
            f"<b>{sign}{fmt_amount(tx.amount)}</b>"
        )
    return "\n".join(lines)


@router.message(Command("balance"))
@router.message(TextIn({"баланс", "монеты", "кошелёк", "кошелек", "б"}))
async def cmd_balance(message: Message, db: Database, user: User) -> None:
    fresh = await get_user(db, user.id) or user
    await message.answer(
        f"💰 <b>Баланс:</b> {coins(fresh.balance)}", reply_markup=profile_keyboard()
    )


@router.message(Command("history"))
@router.message(TextIn({"история", "транзакции"}))
async def cmd_history(message: Message, db: Database, user: User) -> None:
    await message.answer(await render_history(db, user.id))


@router.callback_query(F.data == "user:bonus")
async def cb_bonus(
    callback: CallbackQuery,
    db: Database,
    user: User,
    economy: EconomyService,
    settings_service: SettingsService,
    bot: Bot,
) -> None:
    chat = callback.message.chat if callback.message else None
    if chat is not None and chat.type != "private":
        if callback.message:
            await callback.message.answer(await _bonus_private_hint(bot))
        await callback.answer("Бонус — только в личке с ботом", show_alert=True)
        return

    text = await _claim_bonus(db, economy, user, settings_service)
    if callback.message:
        await callback.message.answer(text)
    await callback.answer()


@router.message(Command("bonus"))
@router.message(TextIn({"бонус", "daily", "ежедневный"}))
async def cmd_bonus(
    message: Message,
    db: Database,
    user: User,
    economy: EconomyService,
    settings_service: SettingsService,
    bot: Bot,
) -> None:
    # Бонус — только в личке с ботом: в группах его требуют все подряд.
    if message.chat.type != "private":
        await message.answer(await _bonus_private_hint(bot))
        return
    await message.answer(await _claim_bonus(db, economy, user, settings_service))


async def _bonus_private_hint(bot: Bot) -> str:
    """Объяснение, что бонус выдаётся только в личке с ботом."""
    text = (
        "🎁 <b>Бонус выдаётся только в личке с ботом.</b>\n"
        "В группах и каналах бонус не начисляется."
    )
    try:
        me = await bot.get_me()
    except TelegramAPIError:
        return text
    return f"{text}\n\n👉 @{me.username}"


async def _claim_bonus(
    db: Database, economy: EconomyService, user: User, settings_service: SettingsService
) -> str:
    fresh = await get_user(db, user.id) or user
    if fresh.last_bonus_at is not None:
        elapsed = now() - fresh.last_bonus_at
        if elapsed < BONUS_COOLDOWN:
            remaining = humanize_delta(BONUS_COOLDOWN - elapsed)
            return f"⏳ Бонус уже получен.\nСледующий через <b>{remaining}</b>."

    amount = settings_service.daily_bonus
    new_balance = await economy.try_claim_bonus(fresh.id, amount, BONUS_COOLDOWN)
    if new_balance is None:
        return "⏳ Бонус уже получен. Попробуйте позже."

    return (
        f"🎁 <b>Ежедневный бонус:</b> +{fmt_amount(amount)} 🪙\n"
        f"💰 Новый баланс: <b>{coins(new_balance)}</b>\n"
        "Возвращайтесь через 24 часа!"
    )


@router.message(Command("transfer"))
async def cmd_transfer(
    message: Message, db: Database, economy: EconomyService, user: User
) -> None:
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        await message.answer(
            "💸 <b>Перевод монет</b>\n\n"
            "Формат: <code>/transfer @ник 100</code>\n"
            "или: <code>/transfer 123456789 100</code>"
        )
        return

    target = parse_user_target(parts[1])
    amount = parse_positive_int(parts[2])
    if target is None or amount is None:
        await message.answer("❌ Неверный формат. Пример: <code>/transfer @ник 100</code>")
        return

    recipient: User | None = None
    if target.user_id is not None:
        recipient = await get_user(db, target.user_id)
    elif target.username is not None:
        recipient = await get_user_by_username(db, target.username)

    if recipient is None:
        await message.answer("❌ Игрок не найден. Он должен хотя бы раз запустить бота.")
        return
    if recipient.id == user.id:
        await message.answer("❌ Нельзя перевести монеты самому себе.")
        return

    try:
        sender_balance, _ = await economy.transfer(user.id, recipient.id, amount)
    except InsufficientFunds:
        fresh = await get_user(db, user.id) or user
        await message.answer(f"❌ Недостаточно монет. Ваш баланс: {coins(fresh.balance)}")
        return

    await message.answer(
        f"✅ Переведено <b>{fmt_amount(amount)}</b> 🪙 игроку {recipient.mention}\n"
        f"💰 Ваш баланс: <b>{coins(sender_balance)}</b>"
    )
