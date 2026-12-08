"""Главное меню админ-панели."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.queries import total_balance, total_users
from bot.handlers.admin.common import admin_router
from bot.keyboards.admin import admin_menu_keyboard
from bot.utils.text import fmt_amount

router = admin_router("admin:menu")

ADMIN_HELP = """🛠 <b>Админ-панель</b>

<b>Команды</b>
/admin — панель с кнопками
/give &lt;ID|@ник&gt; &lt;сумма&gt; — начислить
/take &lt;ID|@ник&gt; &lt;сумма&gt; — списать
/setbal &lt;ID|@ник&gt; &lt;сумма&gt; — установить баланс
/zero &lt;ID|@ник&gt; — обнулить баланс
/wall &lt;ID|@ник&gt; — баланс и история
/userinfo &lt;ID|@ник&gt; — карточка игрока
/ban &lt;ID|@ник&gt; [причина] — забанить
/unban &lt;ID|@ник&gt; — разбанить
/recent — последние регистрации
/stats — статистика за 24 ч / 7 дней / 30 дней
/broadcast &lt;текст&gt; — рассылка (аудиторию можно выбрать кнопкой)
/setbonus &lt;сумма&gt; — размер бонуса
/setwelcome &lt;сумма&gt; — бонус новичка (один раз при первом запуске)
/settip &lt;сумма&gt; — чаевые за ответ «+»
/setchat &lt;ссылка&gt; — официальный чат (off — убрать)
/setcooldown &lt;сек&gt; — пауза кнопок рулетки (0 — без паузы)
/toggle &lt;roulette|duel|ttt&gt; — вкл/выкл игру
/adminlogs — журнал действий

<b>Рассылка</b>
Аудитория выбирается кнопкой. Сообщение может быть текстом,
фото, видео или GIF — с подписью. Кнопки-ссылки добавляются после
строки <code>---</code>, по одной на строку:
<code>Наш чат | https://t.me/your_chat</code>
До 8 кнопок. Перед отправкой бот пришлёт предпросмотр.

<b>Списки и поиск</b>
Кнопка «Пользователи» → «Список игроков» — страницы и поиск
по ID, @нику или имени.

<b>Модераторы</b>
«Настройки» → «Модераторы»: добавить игрока по ID или @нику
и убрать его тем же списком.

<b>Промокоды</b>
/newpromo &lt;код&gt; &lt;сумма&gt; [активаций] — создать
/promophoto &lt;код&gt; — фото карточки (ответом на фото)
/promoexpire &lt;код&gt; &lt;дней|дата|off&gt; — срок действия
/promos — список кодов
/stoppromo &lt;код&gt; — выключить (история активаций остаётся)
/delpromo &lt;код&gt; — удалить вместе с историей активаций
"""


async def _menu_text(db: Database) -> str:
    users = await total_users(db)
    money = await total_balance(db)
    return (
        "🛠 <b>Админ-панель</b>\n\n"
        f"👥 Игроков: <b>{users}</b>\n"
        f"💰 Монет в экономике: <b>{fmt_amount(money)}</b> 🪙\n\n"
        "Выберите раздел:"
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message, db: Database, state: FSMContext) -> None:
    await state.clear()
    await message.answer(await _menu_text(db), reply_markup=admin_menu_keyboard())


@router.message(Command("adminhelp"))
async def cmd_admin_help(message: Message) -> None:
    await message.answer(ADMIN_HELP)


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    text = await _menu_text(db)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=admin_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:close")
async def cb_close(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        try:
            await callback.message.delete()
        except Exception:
            await callback.message.edit_text("Панель закрыта.")
    await callback.answer()
