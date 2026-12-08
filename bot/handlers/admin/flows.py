"""Пошаговые сценарии админ-панели и выполнение действий."""

from __future__ import annotations

import asyncio

from aiogram import Bot, F
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import (
    get_transactions,
    get_user,
    set_ban,
)
from bot.handlers.admin.common import (
    admin_router,
    format_target_summary,
    log_admin,
    resolve_target,
    user_card,
)
from bot.handlers.admin.states import AdminFlow
from bot.keyboards.admin import back_to_menu_keyboard, confirm_keyboard, flow_cancel_keyboard
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.audience import recipient_ids, segment_title
from bot.services.notify import notify_user
from bot.services.settings import (
    KEY_DAILY_BONUS,
    KEY_MIN_BET,
    KEY_TIP,
    KEY_WELCOME_BONUS,
    SettingsService,
)
from bot.utils.text import coins, escape, fmt_amount, tx_label
from bot.utils.time import format_dt
from bot.utils.validators import parse_positive_int

router = admin_router("admin:flows")

AMOUNT_ACTIONS = {"credit", "debit", "set", "bonus", "welcome", "min_bet", "tip"}
NO_CONFIRM_ACTIONS = {"info", "history"}

ACTION_TITLES = {
    "credit": "начислить монеты",
    "debit": "списать монеты",
    "set": "установить баланс",
    "zero": "обнулить баланс",
    "ban": "забанить игрока",
    "unban": "разбанить игрока",
    "bonus": "изменить ежедневный бонус",
    "welcome": "изменить бонус новичка",
    "min_bet": "изменить минимальную ставку",
    "tip": "изменить чаевые за ответ «+»",
    "broadcast": "отправить рассылку",
}


# --------------------------------------------------------------------------- #
# Запуск сценариев
# --------------------------------------------------------------------------- #
async def begin_user_flow(callback: CallbackQuery, state: FSMContext, action: str) -> None:
    await state.clear()
    await state.set_state(AdminFlow.user)
    await state.update_data(action=action)
    if callback.message:
        await callback.message.answer(
            f"🔍 <b>{ACTION_TITLES[action].capitalize()}</b>\n\n"
            "Отправьте ID игрока или @username:",
            reply_markup=flow_cancel_keyboard(),
        )
    await callback.answer()


async def begin_amount_flow(
    callback: CallbackQuery,
    state: FSMContext,
    action: str,
    *,
    admin_id: int,
) -> None:
    await state.clear()
    await state.set_state(AdminFlow.amount)
    await state.update_data(action=action, target_id=admin_id, target_name="себе")
    prompts = {
        "credit": "Сколько монет начислить?",
        "debit": "Сколько монет снять?",
        "bonus": "Новый размер ежедневного бонуса:",
        "welcome": "Новый бонус новичка (один раз при первом запуске):",
        "min_bet": "Новая минимальная ставка:",
        "tip": "Сколько монет отправлять, когда отвечают «+» на сообщение игрока?",
    }
    if callback.message:
        await callback.message.answer(
            f"✏️ {prompts[action]}", reply_markup=flow_cancel_keyboard()
        )
    await callback.answer()


async def begin_broadcast(
    callback: CallbackQuery, state: FSMContext, segment: str = "all"
) -> None:
    await state.clear()
    await state.set_state(AdminFlow.text)
    await state.update_data(action="broadcast", segment=segment)
    if callback.message:
        await callback.message.answer(
            f"📢 Аудитория: <b>{segment_title(segment)}</b>\n\n"
            "Отправьте текст рассылки (HTML поддерживается):",
            reply_markup=flow_cancel_keyboard(),
        )
    await callback.answer()


# --------------------------------------------------------------------------- #
# Шаги ввода
# --------------------------------------------------------------------------- #
@router.message(AdminFlow.user, F.text)
async def flow_user(
    message: Message,
    state: FSMContext,
    db: Database,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    data = await state.get_data()
    action: str = data.get("action", "")
    raw = (message.text or "").strip()

    if raw.lower() in {"отмена", "cancel", "/cancel"}:
        await state.clear()
        await message.answer("❌ Действие отменено.")
        return

    user = await resolve_target(db, raw)
    if user is None:
        await message.answer(
            "❌ Игрок не найден. Отправьте числовой ID или @username (игрок должен "
            "хотя бы раз запускать бота)."
        )
        return

    await state.update_data(
        target_id=user.id, target_name=user.display_name
    )

    if action in NO_CONFIRM_ACTIONS:
        await state.clear()
        text = await action_info(db, user)
        await message.answer(text)
        return

    if action in AMOUNT_ACTIONS:
        await state.set_state(AdminFlow.amount)
        await message.answer(
            f"👤 Игрок: {format_target_summary(user)}\n\n✏️ Введите сумму:"
        )
        return

    await state.set_state(AdminFlow.confirm)
    await message.answer(
        await render_confirmation(data | {"target_id": user.id, "target_name": user.display_name}),
        reply_markup=confirm_keyboard(),
    )


@router.message(AdminFlow.amount, F.text)
async def flow_amount(
    message: Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    raw = (message.text or "").strip()

    if raw.lower() in {"отмена", "cancel", "/cancel"}:
        await state.clear()
        await message.answer("❌ Действие отменено.")
        return

    amount = parse_positive_int(raw)
    if amount is None:
        await message.answer("❌ Введите целое положительное число.")
        return

    await state.update_data(amount=amount)

    await state.set_state(AdminFlow.confirm)
    await message.answer(
        await render_confirmation(data | {"amount": amount}), reply_markup=confirm_keyboard()
    )


@router.message(AdminFlow.text, F.text)
async def flow_broadcast_text(message: Message, state: FSMContext, db: Database) -> None:
    text = (message.text or "").strip()
    if text.lower() in {"отмена", "cancel", "/cancel"}:
        await state.clear()
        await message.answer("❌ Рассылка отменена.")
        return

    data = await state.get_data()
    segment = str(data.get("segment", "all"))
    recipients = len(await recipient_ids(db, segment))
    await state.update_data(text=text, recipients=recipients)
    await state.set_state(AdminFlow.confirm)
    await message.answer(
        f"📢 <b>Черновик рассылки</b>\n\n{text}\n\n"
        f"👥 Аудитория: <b>{segment_title(segment)}</b>\n"
        f"Получателей: <b>{recipients}</b>\n\nОтправить?",
        reply_markup=confirm_keyboard(),
    )


# --------------------------------------------------------------------------- #
# Подтверждение
# --------------------------------------------------------------------------- #
@router.callback_query(F.data == "adm:flow:no")
async def flow_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text("❌ Действие отменено.")
    await callback.answer()


@router.callback_query(F.data == "adm:flow:ok", AdminFlow.confirm)
async def flow_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    economy: EconomyService,
    settings_service: SettingsService,
    bot: Bot,
) -> None:
    data = await state.get_data()
    await state.clear()
    admin_id = callback.from_user.id
    try:
        result = await execute_action(
            data,
            admin_id=admin_id,
            db=db,
            economy=economy,
            settings_service=settings_service,
            bot=bot,
        )
    except InsufficientFunds as error:
        result = (
            f"❌ Недостаточно монет у игрока: на балансе {coins(error.balance)}."
        )
    except Exception as error:  # pragma: no cover - защита панели
        result = f"❌ Ошибка выполнения: {escape(str(error))}"

    if callback.message:
        await callback.message.edit_text(result, reply_markup=back_to_menu_keyboard())
    await callback.answer("Готово")


@router.callback_query(F.data == "adm:flow:ok")
async def flow_stale(callback: CallbackQuery) -> None:
    """Подтверждение без активного сценария (устаревшая кнопка)."""
    await callback.answer("⌛️ Действие устарело", show_alert=True)


# --------------------------------------------------------------------------- #
# Рендер и выполнение
# --------------------------------------------------------------------------- #
async def render_confirmation(data: dict) -> str:
    action: str = data.get("action", "")
    amount: int | None = data.get("amount")
    target_name: str = data.get("target_name", "—")
    target_id = data.get("target_id")

    lines = [f"⚠️ <b>Подтвердите действие:</b> {ACTION_TITLES.get(action, action)}", ""]
    if action == "broadcast":
        lines.append(
            f"👥 Аудитория: <b>{segment_title(str(data.get('segment', 'all')))}</b>"
        )
        lines.append(f"Получателей: <b>{data.get('recipients', 0)}</b>")
    else:
        if action not in {"bonus", "welcome", "min_bet"}:
            lines.append(
                f"👤 Игрок: <b>{escape(target_name)}</b>"
                + (f" (<code>{target_id}</code>)" if target_id else "")
            )
        if amount is not None:
            lines.append(f"💵 Сумма: <b>{fmt_amount(amount)}</b> 🪙")
    if action == "ban":
        lines.append("🚫 Игрок потеряет доступ к боту.")
    if action == "zero":
        lines.append("🧹 Баланс будет полностью обнулён.")
    lines.append("\nПодтвердить?")
    return "\n".join(lines)


async def action_info(db: Database, user: User) -> str:
    return user_card(user)


async def execute_action(
    data: dict,
    *,
    admin_id: int,
    db: Database,
    economy: EconomyService,
    settings_service: SettingsService,
    bot: Bot,
) -> str:
    action: str = data.get("action", "")
    target_id: int | None = data.get("target_id")
    amount: int | None = data.get("amount")

    if action == "broadcast":
        return await _broadcast(
            bot, db, data.get("text", ""), admin_id, str(data.get("segment", "all"))
        )

    if action == "bonus" and amount is not None:
        await settings_service.set(KEY_DAILY_BONUS, amount)
        await log_admin(db, admin_id, "Изменил ежедневный бонус", f"{amount}")
        return f"✅ Ежедневный бонус теперь <b>{fmt_amount(amount)}</b> 🪙"

    if action == "welcome" and amount is not None:
        await settings_service.set(KEY_WELCOME_BONUS, amount)
        await log_admin(db, admin_id, "Изменил бонус новичка", f"{amount}")
        return (
            f"✅ Бонус новичка теперь <b>{fmt_amount(amount)}</b> 🪙\n"
            "Выдаётся один раз — при первом запуске бота игроком."
        )

    if action == "tip" and amount is not None:
        await settings_service.set(KEY_TIP, amount)
        await log_admin(db, admin_id, "Изменнил чаевые «+»", f"{amount}")
        return f"✅ Ответ «+» теперь отправляет <b>{fmt_amount(amount)}</b> 🪙"

    if action == "min_bet" and amount is not None:
        await settings_service.set(KEY_MIN_BET, amount)
        await log_admin(db, admin_id, "Изменил минимальную ставку", f"{amount}")
        return f"✅ Минимальная ставка: <b>{fmt_amount(amount)}</b> 🪙"

    if target_id is None:
        return "❌ Не указан игрок."

    user = await get_user(db, target_id)
    if user is None:
        return "❌ Игрок не найден."

    if action == "credit" and amount:
        balance = await economy.change_balance(
            user.id,
            amount,
            kind="admin_credit",
            description=f"Начисление админом {admin_id}",
        )
        await log_admin(db, admin_id, "Начислил монеты", f"{user.id}: +{amount}")
        await notify_user(
            bot,
            user.id,
            "🎁 <b>Начисление монет</b>\n\n"
            f"Администратор начислил вам <b>{fmt_amount(amount)}</b> 🪙\n"
            f"💰 Ваш баланс: <b>{coins(balance)}</b>",
        )
        return (
            f"✅ Начислено <b>{fmt_amount(amount)}</b> 🪙 игроку "
            f"{escape(user.display_name)}\n💰 Баланс: <b>{coins(balance)}</b>"
        )

    if action == "debit" and amount:
        new_balance = await economy.change_balance(
            user.id,
            -amount,
            kind="admin_debit",
            description=f"Списание админом {admin_id}",
        )
        await log_admin(db, admin_id, "Списал монеты", f"{user.id}: -{amount}")
        return (
            f"✅ Списано <b>{fmt_amount(amount)}</b> 🪙 у игрока "
            f"{escape(user.display_name)}\n💰 Баланс: <b>{coins(new_balance)}</b>"
        )

    if action == "set" and amount is not None:
        new_balance = await economy.set_balance(
            user.id, amount, description=f"Баланс установлен админом {admin_id}"
        )
        await log_admin(db, admin_id, "Установил баланс", f"{user.id}: {amount}")
        return (
            f"✅ Баланс игрока {escape(user.display_name)} установлен: "
            f"<b>{coins(new_balance)}</b>"
        )

    if action == "zero":
        await economy.set_balance(
            user.id, 0, description=f"Баланс обнулён админом {admin_id}"
        )
        await log_admin(db, admin_id, "Обнулил баланс", f"{user.id}")
        return f"✅ Баланс игрока {escape(user.display_name)} обнулён."

    if action == "ban":
        await set_ban(db, user.id, banned=True, admin_id=admin_id, reason="бан администратором")
        await log_admin(db, admin_id, "Забанил игрока", f"{user.id}")
        return f"🚫 Игрок {escape(user.display_name)} забанен."

    if action == "unban":
        await set_ban(db, user.id, banned=False, admin_id=admin_id)
        await log_admin(db, admin_id, "Разбанил игрока", f"{user.id}")
        return f"✅ Игрок {escape(user.display_name)} разбанен."

    if action == "history":
        transactions = await get_transactions(db, user.id, limit=10)
        if not transactions:
            return f"📜 У игрока {escape(user.display_name)} нет транзакций."
        lines = [f"📜 <b>История</b> {escape(user.display_name)}", ""]
        for tx in transactions:
            sign = "+" if tx.amount > 0 else ""
            lines.append(
                f"{format_dt(tx.created_at)} · {tx_label(tx.kind)}: "
                f"<b>{sign}{fmt_amount(tx.amount)}</b>"
            )
        return "\n".join(lines)

    return "❌ Неизвестное действие."


async def _broadcast(
    bot: Bot, db: Database, text: str, admin_id: int, segment: str = "all"
) -> str:
    if not text.strip():
        return "❌ Пустой текст рассылки."
    recipients = await recipient_ids(db, segment)
    sent = 0
    blocked = 0
    failed = 0
    for user_id in recipients:
        try:
            await bot.send_message(user_id, text, disable_web_page_preview=True)
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
        except TelegramAPIError:
            failed += 1
        except Exception:  # noqa: BLE001 — одна ошибка не должна рвать рассылку
            failed += 1
        await asyncio.sleep(0.05)
    await log_admin(
        db,
        admin_id,
        "Рассылка",
        f"{segment_title(segment)}: отправлено={sent}, "
        f"заблокировали={blocked}, ошибок={failed}",
    )
    return (
        f"📢 Рассылка завершена.\n"
        f"👥 Аудитория: <b>{segment_title(segment)}</b>\n"
        f"✅ Доставлено: <b>{sent}</b>\n"
        f"🚫 Заблокировали бота: <b>{blocked}</b>\n"
        f"⚠️ Ошибок: <b>{failed}</b>"
    )
