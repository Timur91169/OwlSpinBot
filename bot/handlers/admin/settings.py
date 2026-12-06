"""Настройки бота: бонус, лимиты ставок, включение игр."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.handlers.admin.common import admin_router, log_admin
from bot.handlers.admin.flows import begin_amount_flow
from bot.handlers.admin.states import AdminFlow
from bot.keyboards.admin import flow_cancel_keyboard, settings_menu_keyboard
from bot.services.settings import (
    KEY_DAILY_BONUS,
    KEY_DUEL,
    KEY_MIN_BET,
    KEY_OFFICIAL_CHAT,
    KEY_ROULETTE,
    KEY_TICTACTOE,
    KEY_TIP,
    KEY_WELCOME_BONUS,
    SettingsService,
)
from bot.utils.text import fmt_amount
from bot.utils.validators import parse_positive_int

router = admin_router("admin:settings")

TOGGLES: dict[str, tuple[str, str]] = {
    "roulette": (KEY_ROULETTE, "Рулетка"),
    "duel": (KEY_DUEL, "Дуэль"),
    "ttt": (KEY_TICTACTOE, "Крестики-нолики"),
}

SETTINGS_TEXT = (
    "⚙️ <b>Настройки</b>\n\n"
    "Меняйте параметры кнопками ниже. Команды:\n"
    "<code>/setbonus 500</code> — ежедневный бонус\n"
    "<code>/setwelcome 1000000</code> — бонус новичка (один раз при первом запуске)\n"
    "<code>/settip 100</code> — чаевые за ответ «+»\n"
    "<code>/setchat https://t.me/...</code> — ссылка на официальный чат\n"
    "<code>/setchat off</code> — убрать ссылку\n"
    "<code>/toggle roulette</code> — включить/выключить игру"
)


@router.callback_query(F.data == "adm:set")
async def cb_settings_menu(
    callback: CallbackQuery, settings_service: SettingsService, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            SETTINGS_TEXT, reply_markup=settings_menu_keyboard(settings_service)
        )
    await callback.answer()


@router.callback_query(F.data == "adm:set:bonus")
async def cb_bonus(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_amount_flow(callback, state, "bonus", admin_id=callback.from_user.id)


@router.callback_query(F.data == "adm:set:welcome")
async def cb_welcome(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_amount_flow(callback, state, "welcome", admin_id=callback.from_user.id)


@router.callback_query(F.data == "adm:set:minbet")
async def cb_minbet(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_amount_flow(callback, state, "min_bet", admin_id=callback.from_user.id)


@router.callback_query(F.data == "adm:set:tip")
async def cb_tip(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_amount_flow(callback, state, "tip", admin_id=callback.from_user.id)


@router.callback_query(F.data == "adm:set:chat")
async def cb_chat(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminFlow.chat)
    if callback.message:
        await callback.message.answer(
            "💬 <b>Официальный чат</b>\n\n"
            "Отправьте ссылку на вашу группу: <code>https://t.me/...</code>\n"
            "Она появится кнопкой в профиле, в /start и в /help.\n\n"
            "Чтобы убрать ссылку — отправьте <code>off</code>.",
            reply_markup=flow_cancel_keyboard(),
        )
    await callback.answer()


@router.message(AdminFlow.chat, F.text)
async def flow_chat(
    message: Message, state: FSMContext, db: Database, settings_service: SettingsService
) -> None:
    raw = (message.text or "").strip()
    if raw.lower() in {"отмена", "cancel", "/cancel"}:
        await state.clear()
        await message.answer("❌ Действие отменено.")
        return

    await state.clear()
    if raw.lower() in {"off", "нет", "убрать", "-"}:
        await settings_service.set(KEY_OFFICIAL_CHAT, "")
        await log_admin(db, message.from_user.id, "Убрал ссылку на чат")
        await message.answer(
            "✅ Ссылка удалена.",
            reply_markup=settings_menu_keyboard(settings_service),
        )
        return

    if not raw.startswith(("https://", "http://")) or " " in raw:
        await message.answer(
            "❌ Нужна ссылка вида <code>https://t.me/your_chat</code>.",
            reply_markup=settings_menu_keyboard(settings_service),
        )
        return

    await settings_service.set(KEY_OFFICIAL_CHAT, raw)
    await log_admin(db, message.from_user.id, "Изменил ссылку на чат", raw)
    await message.answer(
        "✅ Ссылка на официальный чат сохранена.\n"
        "Она видна в профиле, /start и /help.",
        reply_markup=settings_menu_keyboard(settings_service),
    )


@router.message(Command("setchat"))
async def cmd_setchat(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    raw = (command.args or "").strip()
    if not raw:
        await message.answer(
            "Формат: <code>/setchat https://t.me/your_chat</code>\n"
            "Убрать: <code>/setchat off</code>"
        )
        return
    if raw.lower() in {"off", "нет", "убрать", "-"}:
        await settings_service.set(KEY_OFFICIAL_CHAT, "")
        await log_admin(db, message.from_user.id, "Убрал ссылку на чат")
        await message.answer("✅ Ссылка на чат удалена.")
        return
    if not raw.startswith(("https://", "http://")):
        await message.answer("❌ Нужна ссылка вида <code>https://t.me/your_chat</code>.")
        return
    await settings_service.set(KEY_OFFICIAL_CHAT, raw)
    await log_admin(db, message.from_user.id, "Изменил ссылку на чат", raw)
    await message.answer(f"✅ Официальный чат: {raw}")


@router.message(Command("settip"))
async def cmd_settip(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    amount = parse_positive_int(command.args)
    if amount is None:
        await message.answer("Формат: <code>/settip 100</code>")
        return
    await settings_service.set(KEY_TIP, amount)
    await log_admin(db, message.from_user.id, "Изменил чаевые «+»", str(amount))
    await message.answer(
        f"✅ Ответ «+» теперь отправляет <b>{fmt_amount(amount)}</b> 🪙"
    )


@router.callback_query(F.data.startswith("adm:set:toggle:"))
async def cb_toggle(
    callback: CallbackQuery,
    db: Database,
    settings_service: SettingsService,
    state: FSMContext,
) -> None:
    await state.clear()
    key_name = (callback.data or "").rsplit(":", 1)[-1]
    entry = TOGGLES.get(key_name)
    if entry is None:
        await callback.answer("Неизвестная игра", show_alert=True)
        return

    setting_key, title = entry
    new_value = not settings_service.game_enabled(setting_key)
    await settings_service.set(setting_key, new_value)
    await log_admin(
        db,
        callback.from_user.id,
        "Переключил игру",
        f"{title}: {'вкл' if new_value else 'выкл'}",
    )
    if callback.message:
        await callback.message.edit_text(
            SETTINGS_TEXT, reply_markup=settings_menu_keyboard(settings_service)
        )
    await callback.answer(f"{title}: {'включена' if new_value else 'выключена'}")


@router.message(Command("setbonus"))
async def cmd_setbonus(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    amount = parse_positive_int(command.args)
    if amount is None:
        await message.answer("Формат: <code>/setbonus 500</code>")
        return
    await settings_service.set(KEY_DAILY_BONUS, amount)
    await log_admin(db, message.from_user.id, "Изменил ежедневный бонус", str(amount))
    await message.answer(f"✅ Ежедневный бонус: <b>{fmt_amount(amount)}</b> 🪙")


@router.message(Command("setwelcome"))
async def cmd_setwelcome(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    amount = parse_positive_int(command.args)
    if amount is None:
        await message.answer("Формат: <code>/setwelcome 1000000</code>")
        return
    await settings_service.set(KEY_WELCOME_BONUS, amount)
    await log_admin(db, message.from_user.id, "Изменил бонус новичка", str(amount))
    await message.answer(
        f"✅ Бонус новичка: <b>{fmt_amount(amount)}</b> 🪙\n"
        "Выдаётся один раз — при первом запуске бота игроком."
    )


@router.message(Command("toggle"))
async def cmd_toggle(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    key_name = (command.args or "").strip().lower()
    entry = TOGGLES.get(key_name)
    if entry is None:
        await message.answer(
            "Формат: <code>/toggle roulette|duel|ttt</code>"
        )
        return
    setting_key, title = entry
    new_value = not settings_service.game_enabled(setting_key)
    await settings_service.set(setting_key, new_value)
    await log_admin(
        db,
        message.from_user.id,
        "Переключил игру",
        f"{title}: {'вкл' if new_value else 'выкл'}",
    )
    await message.answer(
        f"{'✅' if new_value else '⛔️'} {title}: "
        f"{'включена' if new_value else 'выключена'}"
    )


@router.message(Command("limits"))
async def cmd_limits(message: Message, settings_service: SettingsService) -> None:
    await message.answer(
        f"📉 Мин. ставка: <b>{fmt_amount(settings_service.min_bet)}</b> 🪙\n"
        "📈 Максимальной ставки нет: ограничивает только баланс игрока."
    )


@router.message(Command("setlimits"))
async def cmd_setlimits(
    message: Message,
    command: CommandObject,
    db: Database,
    settings_service: SettingsService,
) -> None:
    minimum = parse_positive_int(command.args)
    if minimum is None:
        await message.answer("Формат: <code>/setlimits 10</code>")
        return
    await settings_service.set(KEY_MIN_BET, minimum)
    await log_admin(
        db, message.from_user.id, "Изменил минимальную ставку", f"{minimum}"
    )
    await message.answer(
        f"✅ Минимальная ставка: {fmt_amount(minimum)} 🪙 (максимум не ограничен)"
    )
