"""Управление валютой: меню, команды и быстрые действия."""

from __future__ import annotations

from aiogram import Bot, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import get_transactions, get_user
from bot.handlers.admin.common import (
    admin_router,
    log_admin,
    resolve_target,
    user_card,
)
from bot.handlers.admin.flows import begin_amount_flow, begin_user_flow
from bot.keyboards.admin import currency_menu_keyboard
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.notify import notify_user
from bot.utils.text import coins, escape, fmt_amount, mention, tx_label
from bot.utils.time import format_dt
from bot.utils.validators import parse_positive_int

router = admin_router("admin:currency")

CURRENCY_TEXT = (
    "💰 <b>Управление валютой</b>\n\n"
    "Выберите действие кнопкой или используйте команды:\n"
    "<code>/give 123456 500</code> — начислить\n"
    "<code>/take 123456 500</code> — списать\n"
    "<code>/setbal 123456 1000</code> — установить баланс\n"
    "<code>/zero 123456</code> — обнулить\n"
    "<code>/wall 123456</code> — баланс и история"
)


@router.callback_query(F.data == "adm:cur")
async def cb_currency_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            CURRENCY_TEXT, reply_markup=currency_menu_keyboard()
        )
    await callback.answer()


@router.callback_query(F.data == "adm:cur:self_credit")
async def cb_self_credit(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await begin_amount_flow(
        callback, state, "credit", admin_id=callback.from_user.id
    )


@router.callback_query(F.data == "adm:cur:self_debit")
async def cb_self_debit(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_amount_flow(
        callback, state, "debit", admin_id=callback.from_user.id
    )


@router.callback_query(F.data == "adm:cur:credit")
async def cb_credit(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "credit")


@router.callback_query(F.data == "adm:cur:debit")
async def cb_debit(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "debit")


@router.callback_query(F.data == "adm:cur:set")
async def cb_set(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "set")


@router.callback_query(F.data == "adm:cur:zero")
async def cb_zero(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "zero")


@router.callback_query(F.data == "adm:cur:history")
async def cb_history(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "history")


# --------------------------------------------------------------------------- #
# Команды
# --------------------------------------------------------------------------- #
def _split_args(text: str) -> list[str]:
    return (text or "").split(maxsplit=2)[1:]


async def _expect_target(
    message: Message, db: Database, raw: str | None
) -> User | None:
    if not raw:
        await message.answer("❌ Укажите ID или @username игрока.")
        return None
    user = await resolve_target(db, raw)
    if user is None:
        await message.answer("❌ Игрок не найден (он должен запускать бота).")
        return None
    return user


@router.message(Command("give"))
async def cmd_give(
    message: Message,
    command: CommandObject,
    db: Database,
    economy: EconomyService,
    bot: Bot,
) -> None:
    args = (command.args or "").split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Формат: <code>/give @ник 500</code>")
        return
    user = await _expect_target(message, db, args[0])
    if user is None:
        return
    amount = parse_positive_int(args[1])
    if amount is None:
        await message.answer("❌ Сумма должна быть положительным числом.")
        return

    balance = await economy.change_balance(
        user.id,
        amount,
        kind="admin_credit",
        description=f"Начисление админом {message.from_user.id}",
    )
    await log_admin(db, message.from_user.id, "Начислил монеты", f"{user.id}: +{amount}")
    admin_mention = mention(
        message.from_user.id,
        message.from_user.first_name or str(message.from_user.id),
    )
    await notify_user(
        bot,
        user.id,
        "🎁 <b>Начисление монет</b>\n\n"
        f"{admin_mention} начислил вам <b>{fmt_amount(amount)}</b> 🪙\n"
        f"💰 Ваш баланс: <b>{coins(balance)}</b>",
    )
    await message.answer(
        f"✅ Начислено <b>{fmt_amount(amount)}</b> 🪙 игроку "
        f"{escape(user.display_name)}\n💰 Баланс: <b>{coins(balance)}</b>"
    )


@router.message(Command("take"))
async def cmd_take(
    message: Message, command: CommandObject, db: Database, economy: EconomyService
) -> None:
    args = (command.args or "").split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Формат: <code>/take @ник 500</code>")
        return
    user = await _expect_target(message, db, args[0])
    if user is None:
        return
    amount = parse_positive_int(args[1])
    if amount is None:
        await message.answer("❌ Сумма должна быть положительным числом.")
        return

    try:
        balance = await economy.change_balance(
            user.id,
            -amount,
            kind="admin_debit",
            description=f"Списание админом {message.from_user.id}",
        )
    except InsufficientFunds as error:
        await message.answer(
            f"❌ У игрока только {coins(error.balance)}. Можно списать не больше."
        )
        return

    await log_admin(db, message.from_user.id, "Списал монеты", f"{user.id}: -{amount}")
    await message.answer(
        f"✅ Списано <b>{fmt_amount(amount)}</b> 🪙 у игрока "
        f"{escape(user.display_name)}\n💰 Баланс: <b>{coins(balance)}</b>"
    )


@router.message(Command("setbal"))
async def cmd_setbal(
    message: Message, command: CommandObject, db: Database, economy: EconomyService
) -> None:
    args = (command.args or "").split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Формат: <code>/setbal @ник 1000</code>")
        return
    user = await _expect_target(message, db, args[0])
    if user is None:
        return
    amount = parse_positive_int(args[1])
    if amount is None:
        await message.answer("❌ Сумма должна быть положительным числом.")
        return

    balance = await economy.set_balance(
        user.id, amount, description=f"Баланс установлен админом {message.from_user.id}"
    )
    await log_admin(db, message.from_user.id, "Установил баланс", f"{user.id}: {amount}")
    await message.answer(
        f"✅ Баланс игрока {escape(user.display_name)}: <b>{coins(balance)}</b>"
    )


@router.message(Command("zero"))
async def cmd_zero(
    message: Message, command: CommandObject, db: Database, economy: EconomyService
) -> None:
    user = await _expect_target(message, db, command.args)
    if user is None:
        return
    await economy.set_balance(
        user.id, 0, description=f"Баланс обнулён админом {message.from_user.id}"
    )
    await log_admin(db, message.from_user.id, "Обнулил баланс", f"{user.id}")
    await message.answer(f"🧹 Баланс игрока {escape(user.display_name)} обнулён.")


@router.message(Command("wall", "wallet"))
async def cmd_wallet(
    message: Message, command: CommandObject, db: Database
) -> None:
    user = await _expect_target(message, db, command.args)
    if user is None:
        return
    transactions = await get_transactions(db, user.id, limit=10)
    lines = [user_card(user)]
    if transactions:
        lines.extend(["", "📜 <b>Последние транзакции</b>"])
        for tx in transactions:
            sign = "+" if tx.amount > 0 else ""
            lines.append(
                f"{format_dt(tx.created_at)} · {tx_label(tx.kind)}: "
                f"<b>{sign}{fmt_amount(tx.amount)}</b>"
            )
    else:
        lines.extend(["", "📜 Транзакций нет."])
    await message.answer("\n".join(lines))


@router.message(Command("balanceof"))
async def cmd_balance_of(
    message: Message, command: CommandObject, db: Database
) -> None:
    user = await _expect_target(message, db, args[0] if False else command.args)
    if user is None:
        return
    fresh = await get_user(db, user.id)
    await message.answer(
        f"💰 {escape(user.display_name)}: <b>{coins(fresh.balance if fresh else 0)}</b>"
    )
