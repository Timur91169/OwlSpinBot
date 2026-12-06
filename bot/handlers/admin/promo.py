"""Промокоды: создание в админке, список и выключение."""

from __future__ import annotations

import re

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import PromoCode
from bot.database.queries import (
    create_promocode,
    deactivate_promocode,
    list_promocodes,
)
from bot.handlers.admin.common import admin_router, log_admin
from bot.handlers.admin.states import PromoFlow
from bot.keyboards.admin import promo_menu_keyboard
from bot.utils.text import escape, fmt_amount
from bot.utils.validators import parse_positive_int

router = admin_router("admin:promo")

_CODE_RE = re.compile(r"^[A-Z0-9_-]{3,32}$")
_CANCEL_WORDS = {"отмена", "cancel", "/cancel"}


def normalize_code(raw: str) -> str | None:
    """Приводит код к верхнему регистру и проверяет формат."""
    code = re.sub(r"\s+", "", raw or "").upper()
    return code if _CODE_RE.fullmatch(code) else None


def render_promo(promo: PromoCode) -> str:
    if not promo.active:
        state = "⛔️ выключен"
    elif promo.unlimited:
        state = "♾ без лимита"
    else:
        state = f"осталось {promo.uses_left} из {promo.max_uses}"
    return (
        f"<code>{escape(promo.code)}</code> — <b>{fmt_amount(promo.amount)}</b> 🪙 "
        f"· {state}"
    )


def render_promo_panel(promos: list[PromoCode]) -> str:
    lines = [
        "🎟 <b>Промокоды</b>",
        "",
        "Создать: <code>/newpromo КОД 5000 100</code>",
        "где 5000 — награда, 100 — сколько активаций (0 — без лимита).",
        "Выключить: <code>/delpromo КОД</code>",
        "Игрок активирует: <code>/promo КОД</code>",
    ]
    if promos:
        lines.extend(["", "<b>Последние коды</b>"])
        lines.extend(render_promo(promo) for promo in promos)
    else:
        lines.extend(["", "Промокодов пока нет."])
    return "\n".join(lines)


async def _refresh_panel(callback: CallbackQuery, db: Database) -> None:
    if callback.message:
        await callback.message.edit_text(
            render_promo_panel(await list_promocodes(db)), reply_markup=promo_menu_keyboard()
        )


@router.callback_query(F.data == "adm:promo")
async def cb_promo_menu(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    await _refresh_panel(callback, db)
    await callback.answer()


@router.callback_query(F.data == "adm:promo:create")
async def cb_promo_create(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(PromoFlow.code)
    if callback.message:
        await callback.message.answer(
            "🎟 <b>Новый промокод</b>\n\n"
            "Отправьте код: латинские буквы, цифры, «_» и «-», 3–32 символа.\n"
            "Например: <code>WELCOME</code>"
        )
    await callback.answer()


@router.callback_query(F.data == "adm:promo:list")
async def cb_promo_list(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    await _refresh_panel(callback, db)
    await callback.answer()


@router.message(PromoFlow.code, F.text)
async def flow_promo_code(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw.lower() in _CANCEL_WORDS:
        await state.clear()
        await message.answer("❌ Создание промокода отменено.")
        return

    code = normalize_code(raw)
    if code is None:
        await message.answer(
            "❌ Код может содержать только латинские буквы, цифры, «_» и «-» (3–32 символа)."
        )
        return

    await state.update_data(code=code)
    await state.set_state(PromoFlow.amount)
    await message.answer(
        f"Код: <code>{code}</code>\n\n✏️ Сколько монет начислять за активацию?"
    )


@router.message(PromoFlow.amount, F.text)
async def flow_promo_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw.lower() in _CANCEL_WORDS:
        await state.clear()
        await message.answer("❌ Создание промокода отменено.")
        return

    amount = parse_positive_int(raw)
    if amount is None:
        await message.answer("❌ Введите целое положительное число.")
        return

    await state.update_data(amount=amount)
    await state.set_state(PromoFlow.uses)
    await message.answer(
        f"Награда: <b>{fmt_amount(amount)}</b> 🪙\n\n"
        "✏️ Сколько раз код можно активировать? Отправьте <code>0</code> — без лимита."
    )


@router.message(PromoFlow.uses, F.text)
async def flow_promo_uses(message: Message, state: FSMContext, db: Database) -> None:
    raw = (message.text or "").strip()
    if raw.lower() in _CANCEL_WORDS:
        await state.clear()
        await message.answer("❌ Создание промокода отменено.")
        return

    if raw == "0":
        max_uses = 0
    else:
        parsed = parse_positive_int(raw)
        if parsed is None:
            await message.answer("❌ Введите целое число активаций или 0 для безлимита.")
            return
        max_uses = parsed

    data = await state.get_data()
    await state.clear()
    code = str(data.get("code", ""))
    amount = int(data.get("amount", 0))
    created = await create_promocode(
        db, code=code, amount=amount, max_uses=max_uses, created_by=message.from_user.id
    )
    if not created:
        await message.answer(
            f"❌ Промокод <code>{escape(code)}</code> уже существует. "
            "Придумайте другой код.",
            reply_markup=promo_menu_keyboard(),
        )
        return

    await log_admin(
        db,
        message.from_user.id,
        "Создал промокод",
        f"{code}: {amount}, лимит {max_uses or 'безлимит'}",
    )
    limit = "без ограничений" if max_uses == 0 else f"{max_uses} активаций"
    await message.answer(
        "✅ <b>Промокод создан</b>\n\n"
        f"Код: <code>{escape(code)}</code>\n"
        f"Награда: <b>{fmt_amount(amount)}</b> 🪙\n"
        f"Лимит: {limit}\n\n"
        "Игрок активирует его командой <code>/promo "
        f"{escape(code)}</code>.",
        reply_markup=promo_menu_keyboard(),
    )


@router.message(Command("newpromo"))
async def cmd_newpromo(
    message: Message, command: CommandObject, db: Database
) -> None:
    args = (command.args or "").split()
    if len(args) < 2:
        await message.answer(
            "Формат: <code>/newpromo КОД 5000 100</code>\n"
            "100 — сколько активаций, 0 или пропуск — без лимита."
        )
        return

    code = normalize_code(args[0])
    amount = parse_positive_int(args[1])
    if code is None or amount is None:
        await message.answer(
            "❌ Проверьте код (латиница, цифры, «_», «-») и сумму (целое положительное число)."
        )
        return

    max_uses = 0
    if len(args) >= 3:
        if args[2] == "0":
            max_uses = 0
        else:
            parsed = parse_positive_int(args[2])
            if parsed is None:
                await message.answer("❌ Лимит активаций — целое число или 0.")
                return
            max_uses = parsed

    created = await create_promocode(
        db, code=code, amount=amount, max_uses=max_uses, created_by=message.from_user.id
    )
    if not created:
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> уже существует.")
        return

    await log_admin(
        db,
        message.from_user.id,
        "Создал промокод",
        f"{code}: {amount}, лимит {max_uses or 'безлимит'}",
    )
    limit = "без ограничений" if max_uses == 0 else f"{max_uses} активаций"
    await message.answer(
        f"✅ Промокод <code>{escape(code)}</code>: "
        f"<b>{fmt_amount(amount)}</b> 🪙, {limit}."
    )


@router.message(Command("promos"))
async def cmd_promos(message: Message, db: Database) -> None:
    await message.answer(
        render_promo_panel(await list_promocodes(db)),
        reply_markup=promo_menu_keyboard(),
    )


@router.message(Command("delpromo"))
async def cmd_delpromo(
    message: Message, command: CommandObject, db: Database
) -> None:
    code = normalize_code(command.args or "")
    if code is None:
        await message.answer("Формат: <code>/delpromo КОД</code>")
        return
    if not await deactivate_promocode(db, code):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Выключил промокод", code)
    await message.answer(
        f"⛔️ Промокод <code>{escape(code)}</code> больше не действует.\n"
        "Уже активированные награды остаются у игроков."
    )
