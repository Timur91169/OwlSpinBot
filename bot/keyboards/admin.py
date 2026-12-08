"""Клавиатуры админ-панели."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.audience import SEGMENTS
from bot.services.settings import (
    KEY_DUEL,
    KEY_ROULETTE,
    KEY_TICTACTOE,
    SettingsService,
)
from bot.utils.text import fmt_amount


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💰 Валюта", callback_data="adm:cur")
    builder.button(text="👤 Пользователи", callback_data="adm:usr")
    builder.button(text="📊 Статистика", callback_data="adm:stats")
    builder.button(text="⚙️ Настройки", callback_data="adm:set")
    builder.button(text="🎟 Промокоды", callback_data="adm:promo")
    builder.button(text="📢 Рассылка", callback_data="adm:broadcast")
    builder.button(text="📜 Логи", callback_data="adm:logs")
    builder.button(text="✖️ Закрыть", callback_data="adm:close")
    builder.adjust(2, 2, 2, 2)
    return builder.as_markup()


def promo_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Создать код", callback_data="adm:promo:create")
    builder.button(text="🔄 Обновить", callback_data="adm:promo:list")
    builder.button(text="⬅️ Назад", callback_data="adm:menu")
    builder.adjust(2, 1)
    return builder.as_markup()


def currency_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Выдать себе", callback_data="adm:cur:self_credit")
    builder.button(text="➖ Снять у себя", callback_data="adm:cur:self_debit")
    builder.button(text="➕ Выдать игроку", callback_data="adm:cur:credit")
    builder.button(text="➖ Снять у игрока", callback_data="adm:cur:debit")
    builder.button(text="🎯 Установить баланс", callback_data="adm:cur:set")
    builder.button(text="🧹 Обнулить баланс", callback_data="adm:cur:zero")
    builder.button(text="📜 История игрока", callback_data="adm:cur:history")
    builder.button(text="⬅️ Назад", callback_data="adm:menu")
    builder.adjust(2, 2, 2, 1, 1)
    return builder.as_markup()


def users_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔍 Инфо об игроке", callback_data="adm:usr:info")
    builder.button(text="📋 Список игроков", callback_data="adm:usr:list")
    builder.button(text="🚫 Забанить", callback_data="adm:usr:ban")
    builder.button(text="✅ Разбанить", callback_data="adm:usr:unban")
    builder.button(text="🆕 Последние", callback_data="adm:usr:recent")
    builder.button(text="⬅️ Назад", callback_data="adm:menu")
    builder.adjust(2, 2, 2)
    return builder.as_markup()


def users_page_keyboard(page: int, pages: int) -> InlineKeyboardMarkup:
    """Стрелки страниц, поиск и возврат в меню."""
    navigation = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(text="⬅️", callback_data=f"adm:usr:page:{page - 1}")
        )
    navigation.append(
        InlineKeyboardButton(
            text=f"{page + 1} / {max(pages, 1)}", callback_data=f"adm:usr:page:{page}"
        )
    )
    if page + 1 < pages:
        navigation.append(
            InlineKeyboardButton(text="➡️", callback_data=f"adm:usr:page:{page + 1}")
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            navigation,
            [InlineKeyboardButton(text="🔍 Поиск", callback_data="adm:usr:search")],
            [
                InlineKeyboardButton(
                    text="⬅️ В меню", callback_data="adm:menu"
                )
            ],
        ]
    )


def stats_period_keyboard(days: int = 7) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for value, title in ((1, "24 часа"), (7, "7 дней"), (30, "30 дней")):
        builder.button(
            text=(f"• {title} •" if value == days else title),
            callback_data=f"adm:stats:{value}",
        )
    builder.button(text="⬅️ В меню", callback_data="adm:menu")
    builder.adjust(3, 1)
    return builder.as_markup()


def broadcast_audience_keyboard(
    counts: dict[str, int] | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for key, (title, _hint) in SEGMENTS.items():
        amount = (counts or {}).get(key)
        label = title if amount is None else f"{title} · {amount}"
        builder.button(text=label, callback_data=f"adm:bc:{key}")
    builder.button(text="⬅️ Назад", callback_data="adm:menu")
    builder.adjust(1)
    return builder.as_markup()


def _toggle(value: bool) -> str:
    return "✅" if value else "⛔️"


def settings_menu_keyboard(settings_service: SettingsService) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text=f"🎁 Бонус: {settings_service.daily_bonus}",
        callback_data="adm:set:bonus",
    )
    builder.button(
        text=f"🆕 Бонус новичка: {fmt_amount(settings_service.welcome_bonus)}",
        callback_data="adm:set:welcome",
    )
    builder.button(
        text=f"🫙 Чаевые «+»: {settings_service.tip_amount}",
        callback_data="adm:set:tip",
    )
    builder.button(
        text=(
            "💬 Официальный чат: ✅"
            if settings_service.official_chat
            else "💬 Официальный чат: не задан"
        ),
        callback_data="adm:set:chat",
    )
    builder.button(
        text=f"🎡 Рулетка: {_toggle(settings_service.game_enabled(KEY_ROULETTE))}",
        callback_data="adm:set:toggle:roulette",
    )
    builder.button(
        text=f"⚔️ Дуэль: {_toggle(settings_service.game_enabled(KEY_DUEL))}",
        callback_data="adm:set:toggle:duel",
    )
    builder.button(
        text=f"❌⭕️ КН: {_toggle(settings_service.game_enabled(KEY_TICTACTOE))}",
        callback_data="adm:set:toggle:ttt",
    )
    builder.button(
        text=f"📉 Мин. ставка: {settings_service.min_bet}",
        callback_data="adm:set:minbet",
    )
    builder.button(
        text=f"⏳ Кулдаун рулетки: {settings_service.roulette_cooldown} с",
        callback_data="adm:set:cooldown",
    )
    builder.button(
        text=f"🧑‍⚖️ Модераторы: {len(settings_service.moderator_ids)}",
        callback_data="adm:set:mods",
    )
    builder.button(text="⬅️ Назад", callback_data="adm:menu")
    builder.adjust(2, 2, 3, 3, 1)
    return builder.as_markup()


def moderators_keyboard(moderator_ids: set[int]) -> InlineKeyboardMarkup:
    """Список модераторов: убрать любого и добавить нового."""
    builder = InlineKeyboardBuilder()
    for user_id in sorted(moderator_ids):
        builder.button(
            text=f"➖ {user_id}", callback_data=f"adm:set:mods:del:{user_id}"
        )
    builder.button(text="➕ Добавить модератора", callback_data="adm:set:mods:add")
    builder.button(text="⬅️ Назад", callback_data="adm:set")
    builder.adjust(*([1] * len(moderator_ids)), 1, 1)
    return builder.as_markup()


def confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Подтвердить", callback_data="adm:flow:ok")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:flow:no")],
        ]
    )


def flow_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:flow:no")]
        ]
    )


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ В меню", callback_data="adm:menu")]]
    )
