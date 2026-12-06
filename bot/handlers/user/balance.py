"""Баланс, ежедневный бонус, переводы, чаевые «+» и промокоды."""

from __future__ import annotations

import re
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import (
    find_user,
    get_transactions,
    get_user,
    redeem_promocode,
)
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.notify import notify_user
from bot.services.settings import SettingsService
from bot.utils.filters import TextIn
from bot.utils.text import coins, escape, fmt_amount, tx_label
from bot.utils.time import format_dt, humanize_delta, now
from bot.utils.validators import parse_positive_int

router = Router(name="user:balance")

BONUS_COOLDOWN = timedelta(hours=24)
DEFAULT_TIP = 100

# «+», «+100», «+ 100» ответом на сообщение игрока.
_TIP_RE = re.compile(r"^\+\s*(\d{1,19})?$")
# Промокод словом: «промокод WELCOME».
_PROMO_WORD_RE = re.compile(r"(?i)^промокод\s+\S+$")
_PROMO_CODE_RE = re.compile(r"^[A-Z0-9_-]{3,32}$")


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
    """Только баланс: бонус, топ и история живут в профиле."""
    fresh = await get_user(db, user.id) or user
    await message.answer(
        f"💰 <b>Баланс:</b> {coins(fresh.balance)}\n\n"
        "🎁 Бонус, 🏆 топ и 📜 история — в <b>профиле</b>"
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


# --------------------------------------------------------------------------- #
# Переводы
# --------------------------------------------------------------------------- #
TRANSFER_HINT = (
    "💸 <b>Перевод монет</b>\n\n"
    "<code>/transfer @ник 100</code> — по нику\n"
    "<code>/transfer 123456789 100</code> — по ID\n"
    "<code>/transfer Имя 100</code> — по имени из профиля\n"
    "Ответьте на сообщение игрока: <code>/transfer 100</code> или просто <b>+100</b>"
)


async def _send_coins(
    *,
    message: Message,
    db: Database,
    economy: EconomyService,
    bot: Bot,
    sender: User,
    recipient_id: int,
    amount: int,
    reason: str,
) -> bool:
    """Переводит монеты и уведомляет получателя в личке. `False` — не вышло."""
    recipient = await get_user(db, recipient_id)
    if recipient is None:
        await message.answer(
            "❌ Игрок ещё не запускал бота — попросите его открыть бота и нажать /start."
        )
        return False
    if recipient.id == sender.id:
        await message.answer("❌ Нельзя перевести монеты самому себе.")
        return False

    try:
        sender_balance, recipient_balance = await economy.transfer(
            sender.id,
            recipient.id,
            amount,
            kind_out="tip_out" if reason == "Чаевые" else "transfer_out",
            kind_in="tip_in" if reason == "Чаевые" else "transfer_in",
            reason=reason,
        )
    except InsufficientFunds:
        fresh = await get_user(db, sender.id) or sender
        await message.answer(f"❌ Недостаточно монет. Ваш баланс: {coins(fresh.balance)}")
        return False

    emoji = "🫙" if reason == "Чаевые" else "💸"
    await message.answer(
        f"{emoji} {escape(reason)}: <b>{fmt_amount(amount)}</b> 🪙 игроку "
        f"{recipient.mention}\n💰 Ваш баланс: <b>{coins(sender_balance)}</b>"
    )
    await notify_user(
        bot,
        recipient.id,
        f"{emoji} <b>{escape(reason)}</b>\n\n"
        f"{sender.mention} перевёл вам <b>{fmt_amount(amount)}</b> 🪙\n"
        f"💰 Ваш баланс: <b>{coins(recipient_balance)}</b>",
    )
    return True


@router.message(Command("transfer"))
async def cmd_transfer(
    message: Message, db: Database, economy: EconomyService, user: User, bot: Bot
) -> None:
    parts = (message.text or "").split(maxsplit=2)[1:]
    reply_user = (
        message.reply_to_message.from_user if message.reply_to_message else None
    )

    if len(parts) >= 2:
        target_raw, amount_raw = parts[0], parts[1]
        recipient_id: int | None = None
    elif len(parts) == 1 and reply_user is not None and not reply_user.is_bot:
        target_raw, amount_raw = None, parts[0]
        recipient_id = reply_user.id
    else:
        await message.answer(TRANSFER_HINT)
        return

    amount = parse_positive_int(amount_raw)
    if amount is None:
        await message.answer(
            "❌ Сумма должна быть целым положительным числом.\n\n" + TRANSFER_HINT
        )
        return

    if recipient_id is None:
        recipient = await find_user(db, target_raw or "")
        if recipient is None:
            await message.answer(
                "❌ Игрок не найден. Можно указать ID, @ник или имя из профиля.\n"
                "Если игрок не запускал бота — переведите ответом на его сообщение."
            )
            return
        recipient_id = recipient.id

    await _send_coins(
        message=message,
        db=db,
        economy=economy,
        bot=bot,
        sender=user,
        recipient_id=recipient_id,
        amount=amount,
        reason="Перевод",
    )


@router.message(F.reply_to_message, F.text.regexp(r"^\+\s*\d{0,19}$"))
async def cmd_tip(
    message: Message,
    db: Database,
    economy: EconomyService,
    user: User,
    bot: Bot,
    settings_service: SettingsService,
) -> None:
    """«+» ответом на сообщение игрока — чаевые (по умолчанию из настроек)."""
    match = _TIP_RE.match((message.text or "").strip())
    if match is None:
        return

    reply_user = message.reply_to_message.from_user if message.reply_to_message else None
    if reply_user is None or reply_user.is_bot or reply_user.id == user.id:
        return

    raw_amount = match.group(1)
    amount = parse_positive_int(raw_amount) if raw_amount else settings_service.tip_amount
    if amount is None or amount <= 0:
        amount = DEFAULT_TIP

    await _send_coins(
        message=message,
        db=db,
        economy=economy,
        bot=bot,
        sender=user,
        recipient_id=reply_user.id,
        amount=amount,
        reason="Чаевые",
    )


# --------------------------------------------------------------------------- #
# Промокоды
# --------------------------------------------------------------------------- #
PROMO_HINT = (
    "🎟 <b>Промокод</b>\n\n"
    "Отправьте: <code>/promo КОД</code> или «<b>промокод КОД</b>»"
)

PROMO_ERRORS = {
    "not_found": "❌ Такого промокода нет. Проверьте написание.",
    "inactive": "⛔️ Этот промокод больше не действует.",
    "used": "❌ Вы уже активировали этот промокод.",
    "exhausted": "⛔️ Промокод уже активировали максимальное число раз.",
}


def _normalize_promo(raw: str) -> str | None:
    code = re.sub(r"\s+", "", raw or "").upper()
    return code if _PROMO_CODE_RE.fullmatch(code) else None


async def _activate_promo(
    message: Message,
    db: Database,
    economy: EconomyService,
    user: User,
    raw: str,
) -> None:
    code = _normalize_promo(raw)
    if code is None:
        await message.answer(
            "❌ Код может содержать только латинские буквы, цифры, «_» и «-» (3–32 символа)."
        )
        return

    status, promo = await redeem_promocode(db, code, user.id)
    if status != "ok" or promo is None:
        await message.answer(PROMO_ERRORS.get(status, "❌ Не удалось активировать промокод."))
        return

    balance = await economy.change_balance(
        user.id,
        promo.amount,
        kind="promo",
        description=f"Промокод {promo.code}",
    )
    await message.answer(
        "🎟 <b>Промокод активирован!</b>\n\n"
        f"Код: <code>{promo.code}</code>\n"
        f"Награда: <b>+{fmt_amount(promo.amount)}</b> 🪙\n"
        f"💰 Ваш баланс: <b>{coins(balance)}</b>"
    )


@router.message(Command("promo"))
async def cmd_promo(
    message: Message,
    command: CommandObject,
    db: Database,
    economy: EconomyService,
    user: User,
) -> None:
    raw = (command.args or "").strip()
    if not raw:
        await message.answer(PROMO_HINT)
        return
    await _activate_promo(message, db, economy, user, raw)


@router.message(F.text.regexp(_PROMO_WORD_RE))
async def cmd_promo_word(
    message: Message, db: Database, economy: EconomyService, user: User
) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(PROMO_HINT)
        return
    await _activate_promo(message, db, economy, user, parts[1])
