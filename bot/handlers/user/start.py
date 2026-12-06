"""Регистрация и приветствие."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot.database.models import User
from bot.keyboards.common import profile_keyboard
from bot.services.settings import SettingsService
from bot.utils.text import coins, escape

router = Router(name="user:start")

WELCOME_NEW = """🎰 <b>Добро пожаловать в игру!</b>

Тебе начислен стартовый баланс: <b>{balance}</b>
Твой ID: <code>{user_id}</code>

<b>Игры</b>
🎡 <b>рулетка</b> — красное/чёрное/зеро, числа и диапазоны
⚔️ <b>дуэль 100</b> — вызов игроку 1 на 1
❌⭕️ <b>кн 100</b> — крестики-нолики на монеты

<b>Экономика</b>
🎁 <b>бонус</b> — ежедневная награда
💸 <b>/transfer</b> — перевод по ID, нику или имени
🫙 ответьте на сообщение игрока <b>+100</b> — чаевые
🎟 <b>пром</b> — актуальный промокод и активация кнопкой
👤 <b>профиль</b> · 🏆 <b>топ</b> · 📜 <b>история</b>

Все игры полностью бесплатны — только внутриигровые монеты.
"""

WELCOME_BACK = """👋 <b>С возвращением!</b>

💰 Баланс: <b>{balance}</b>
Игр: {games} · Побед: {wins}

Напиши <b>рулетка</b>, чтобы начать раунд, или открой профиль.
"""

GROUP_WELCOME = """🎰 <b>Игровой бот на связи!</b>

🎡 <b>рулетка</b> — открыть раунд и делать ставки
⚔️ <b>дуэль 100</b> · ❌⭕️ <b>кн 100</b> — игры 1 на 1
🎁 <b>бонус</b> (только в личке с ботом) · 👤 <b>профиль</b> · 🏆 <b>топ</b>
"""


@router.message(CommandStart())
async def cmd_start(
    message: Message, user: User, is_new_user: bool, settings_service: SettingsService
) -> None:
    chat = settings_service.official_chat
    if message.chat.type != "private":
        await message.reply(GROUP_WELCOME)
        return

    if is_new_user:
        await message.answer(
            WELCOME_NEW.format(balance=coins(user.balance), user_id=user.id),
            reply_markup=profile_keyboard(chat),
        )
        return

    await message.answer(
        WELCOME_BACK.format(
            balance=coins(user.balance), games=user.games, wins=user.wins
        ),
        reply_markup=profile_keyboard(chat),
    )


@router.message(Command("help"))
async def cmd_help(message: Message, settings_service: SettingsService) -> None:
    chat = settings_service.official_chat
    text = (
        "📖 <b>Команды</b>\n\n"
        "<b>Профиль</b>\n"
        "/start — регистрация\n"
        "/profile — профиль (бонус, топ, история)\n"
        "/balance — только баланс (или просто «б»)\n"
        "/bonus — ежедневный бонус\n"
        "/history — история транзакций\n"
        "/top — топ игроков\n\n"
        "<b>Монеты</b>\n"
        "/transfer &lt;ID|@ник|имя&gt; &lt;сумма&gt; — перевод\n"
        "/transfer &lt;сумма&gt; ответом на сообщение — перевод игроку\n"
        "Ответ <b>+</b> или <b>+100</b> на сообщение игрока — чаевые "
        f"({settings_service.tip_amount} 🪙 по умолчанию)\n"
        "пром или /promo — актуальный промокод с кнопкой\n"
        "/promo &lt;код&gt; — активировать код вручную\n\n"
        "<b>Игры</b>\n"
        "рулетка · ставки · удвоить · отмена · повторить · го · ва-банк\n"
        "дуэль &lt;ставка&gt; · кн &lt;ставка&gt;\n\n"
        f"Мин. ставка: {settings_service.min_bet} 🪙, максимум не ограничен"
    )
    if chat:
        text += f"\n\n💬 <b>Наш чат:</b> {escape(chat)}"
    await message.answer(text)
