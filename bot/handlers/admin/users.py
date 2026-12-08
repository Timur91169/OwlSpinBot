"""Управление пользователями: бан, разбан, информация, последние регистрации."""

from __future__ import annotations

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot.database.database import Database
from bot.database.queries import latest_users, search_users, set_ban
from bot.handlers.admin.common import (
    admin_router,
    log_admin,
    resolve_target,
    user_card,
)
from bot.handlers.admin.flows import begin_user_flow
from bot.handlers.admin.states import AdminFlow
from bot.keyboards.admin import users_menu_keyboard, users_page_keyboard
from bot.utils.text import escape, fmt_amount
from bot.utils.time import format_dt

router = admin_router("admin:users")

USERS_TEXT = (
    "👤 <b>Пользователи</b>\n\n"
    "📋 «Список игроков» — все игроки по балансу, с поиском и страницами.\n\n"
    "Команды:\n"
    "<code>/userinfo @ник</code> — полная карточка\n"
    "<code>/ban @ник причина</code> — забанить\n"
    "<code>/unban @ник</code> — разбанить\n"
    "<code>/recent</code> — последние регистрации"
)

PAGE_SIZE = 8


@router.callback_query(F.data == "adm:usr")
async def cb_users_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(USERS_TEXT, reply_markup=users_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "adm:usr:info")
async def cb_info(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "info")


@router.callback_query(F.data == "adm:usr:ban")
async def cb_ban(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "ban")


@router.callback_query(F.data == "adm:usr:unban")
async def cb_unban(callback: CallbackQuery, state: FSMContext) -> None:
    await begin_user_flow(callback, state, "unban")


@router.callback_query(F.data == "adm:usr:recent")
async def cb_recent(callback: CallbackQuery, db: Database) -> None:
    text = await _render_recent(db)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=users_menu_keyboard())
    await callback.answer()


async def _render_users_page(
    db: Database, query: str, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    """Страница списка игроков: текст и клавиатура с пагинацией."""
    users, total = await search_users(db, query, page * PAGE_SIZE, PAGE_SIZE)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if page >= pages:
        page = pages - 1
        users, total = await search_users(db, query, page * PAGE_SIZE, PAGE_SIZE)

    lines = [f"📋 <b>Игроки</b> · стр. {page + 1}/{pages} · всего {total}"]
    if query:
        lines.append(f"🔍 Поиск: «{escape(query)}»")
    lines.append("")

    if users:
        start = page * PAGE_SIZE + 1
        for index, user in enumerate(users, start=start):
            ban = " 🚫" if user.is_banned else ""
            seen = format_dt(user.last_seen_at) if user.last_seen_at else "—"
            lines.append(
                f"{index}. {escape(user.display_name)} "
                f"(<code>{user.id}</code>){ban}\n"
                f"   💰 {fmt_amount(user.balance)} 🪙 · 🎮 {user.games} · 🕐 {seen}"
            )
    else:
        lines.append("Никого не нашлось — попробуйте другой запрос.")

    return "\n".join(lines), users_page_keyboard(page, pages)


@router.callback_query(F.data == "adm:usr:list")
async def cb_users_list(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    await state.set_state(AdminFlow.user_search)
    await state.update_data(users_query="")
    text, markup = await _render_users_page(db, "", 0)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("adm:usr:page:"))
async def cb_users_page(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    raw = (callback.data or "").rsplit(":", 1)[-1]
    page = int(raw) if raw.isdigit() else 0
    data = await state.get_data()
    query = str(data.get("users_query", ""))
    text, markup = await _render_users_page(db, query, page)
    if callback.message:
        await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "adm:usr:search")
async def cb_users_search(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminFlow.user_search)
    await state.update_data(users_query="")
    if callback.message:
        await callback.message.answer(
            "🔍 <b>Поиск игрока</b>\n\n"
            "Отправьте ID, @ник или имя. Регистр и кириллица учитываются.\n"
            "Отмена — «отмена»."
        )
    await callback.answer()


@router.message(AdminFlow.user_search, F.text, ~F.text.startswith("/"))
async def flow_users_search(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if raw.lower() in {"отмена", "cancel"}:
        await state.clear()
        await message.answer(
            "Ок, поиск закрыт.", reply_markup=users_menu_keyboard()
        )
        return

    await state.update_data(users_query=raw)
    text, markup = await _render_users_page(db, raw, 0)
    await message.answer(text, reply_markup=markup)


async def _render_recent(db: Database, limit: int = 10) -> str:
    users = await latest_users(db, limit=limit)
    if not users:
        return "🆕 Пользователей пока нет."
    lines = [f"🆕 <b>Последние {len(users)} регистраций</b>", ""]
    for user in users:
        ban = " 🚫" if user.is_banned else ""
        lines.append(
            f"• {escape(user.display_name)} (<code>{user.id}</code>) — "
            f"{format_dt(user.registered_at)}{ban}"
        )
    return "\n".join(lines)


@router.message(Command("userinfo"))
async def cmd_userinfo(
    message: Message, command: CommandObject, db: Database
) -> None:
    if not command.args:
        await message.answer("Формат: <code>/userinfo @ник</code>")
        return
    user = await resolve_target(db, command.args.strip())
    if user is None:
        await message.answer("❌ Игрок не найден.")
        return
    await message.answer(user_card(user))


@router.message(Command("ban"))
async def cmd_ban(message: Message, command: CommandObject, db: Database) -> None:
    args = (command.args or "").split(maxsplit=1)
    if not args:
        await message.answer("Формат: <code>/ban @ник причина</code>")
        return
    user = await resolve_target(db, args[0])
    if user is None:
        await message.answer("❌ Игрок не найден.")
        return
    if user.id == message.from_user.id:
        await message.answer("❌ Нельзя забанить самого себя.")
        return

    reason = args[1].strip() if len(args) > 1 else "нарушение правил"
    await set_ban(
        db, user.id, banned=True, admin_id=message.from_user.id, reason=reason
    )
    await log_admin(db, message.from_user.id, "Забанил игрока", f"{user.id}: {reason}")
    await message.answer(
        f"🚫 Игрок {escape(user.display_name)} забанен.\nПричина: {escape(reason)}"
    )


@router.message(Command("unban"))
async def cmd_unban(message: Message, command: CommandObject, db: Database) -> None:
    if not command.args:
        await message.answer("Формат: <code>/unban @ник</code>")
        return
    user = await resolve_target(db, command.args.strip())
    if user is None:
        await message.answer("❌ Игрок не найден.")
        return
    await set_ban(db, user.id, banned=False, admin_id=message.from_user.id)
    await log_admin(db, message.from_user.id, "Разбанил игрока", f"{user.id}")
    await message.answer(f"✅ Игрок {escape(user.display_name)} разбанен.")


@router.message(Command("recent"))
async def cmd_recent(message: Message, db: Database) -> None:
    await message.answer(await _render_recent(db))
