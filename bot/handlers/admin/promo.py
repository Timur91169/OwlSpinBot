"""Промокоды: создание в админке, список и выключение."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from aiogram import F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import PromoCode
from bot.database.queries import (
    create_promocode,
    deactivate_promocode,
    delete_promocode,
    list_promocodes,
    set_promocode_expiry,
    set_promocode_photo,
)
from bot.handlers.admin.common import admin_router, log_admin
from bot.handlers.admin.states import PromoFlow
from bot.keyboards.admin import promo_menu_keyboard
from bot.utils.text import escape, fmt_amount
from bot.utils.time import UTC, format_dt, now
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
    elif promo.expired:
        state = f"⌛ истёк {format_dt(promo.expires_at)}"
    elif promo.unlimited:
        state = "♾ без лимита"
    else:
        state = f"осталось {promo.uses_left} из {promo.max_uses}"
    extra = ""
    if promo.expires_at is not None and promo.active and not promo.expired:
        extra = f" · до {format_dt(promo.expires_at)}"
    if promo.photo_file_id:
        extra += " · 📷"
    return (
        f"<code>{escape(promo.code)}</code> — <b>{fmt_amount(promo.amount)}</b> 🪙 "
        f"· {state}{extra}"
    )


def render_promo_panel(promos: list[PromoCode]) -> str:
    lines = [
        "🎟 <b>Промокоды</b>",
        "",
        "Создать: <code>/newpromo КОД 5000 100</code>",
        "где 5000 — награда, 100 — сколько активаций (0 — без лимита).",
        "Фото: <code>/promophoto КОД</code> ответом на картинку.",
        "Срок: <code>/promoexpire КОД 7</code> (дней) или дата.",
        "Снять срок: <code>/promoexpire КОД off</code>.",
        "Выключить: <code>/stoppromo КОД</code> (история активаций остаётся)",
        "Удалить: <code>/delpromo КОД</code> (вместе с историей)",
        "Игрок пишет «пром» — видит карточку и кнопку активации.",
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
    await state.set_state(PromoFlow.photo)
    await state.update_data(code=code)
    await message.answer(
        "✅ <b>Промокод создан</b>\n\n"
        f"Код: <code>{escape(code)}</code>\n"
        f"Награда: <b>{fmt_amount(amount)}</b> 🪙\n"
        f"Лимит: {limit}\n\n"
        "Игрок пишет «<b>пром</b>» и активирует кнопкой.\n\n"
        "📷 Пришлите фото для карточки — или «<b>-</b>», чтобы пропустить.",
        reply_markup=promo_menu_keyboard(),
    )


@router.message(Command("newpromo"))
async def cmd_newpromo(
    message: Message, command: CommandObject, db: Database, state: FSMContext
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
    await state.set_state(PromoFlow.photo)
    await state.update_data(code=code)
    await message.answer(
        f"✅ Промокод <code>{escape(code)}</code>: "
        f"<b>{fmt_amount(amount)}</b> 🪙, {limit}.\n\n"
        "📷 Пришлите фото для карточки — или «<b>-</b>», чтобы пропустить."
    )


@router.message(PromoFlow.photo, F.photo)
async def flow_promo_photo(
    message: Message, state: FSMContext, db: Database
) -> None:
    """Фото карточки сразу после создания промокода."""
    data = await state.get_data()
    await state.clear()
    code = str(data.get("code", ""))
    if not message.photo:
        return
    if not await set_promocode_photo(db, code, message.photo[-1].file_id):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Добавил фото промокода", code)
    await message.answer(
        f"📷 Фото сохранено: игроки увидят его в карточке «пром».",
        reply_markup=promo_menu_keyboard(),
    )


@router.message(PromoFlow.photo, F.text)
async def flow_promo_photo_skip(
    message: Message, state: FSMContext
) -> None:
    """Любой текст на шаге фото — просто завершает создание."""
    await state.clear()
    await message.answer(
        "Ок, промокод готов. Фото можно добавить позже: "
        "<code>/promophoto КОД</code> ответом на картинку.",
        reply_markup=promo_menu_keyboard(),
    )


def parse_expiry(raw: str) -> datetime | None:
    """Дата окончания (конец дня UTC): `31.12.2026` или `2026-12-31`."""
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.replace(hour=23, minute=59, second=59, tzinfo=UTC)
    return None


@router.message(Command("promophoto"))
async def cmd_promophoto(
    message: Message, command: CommandObject, db: Database, state: FSMContext
) -> None:
    await state.clear()
    photo = message.reply_to_message.photo if message.reply_to_message else None
    if photo is None:
        await message.answer(
            "📷 Ответьте этой командой на фото:\n<code>/promophoto КОД</code>"
        )
        return
    code = normalize_code(command.args or "")
    if code is None:
        await message.answer("Формат: <code>/promophoto КОД</code> ответом на фото.")
        return
    if not await set_promocode_photo(db, code, photo[-1].file_id):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Добавил фото промокода", code)
    await message.answer(
        f"📷 Фото прикреплено к <code>{escape(code)}</code>.",
        reply_markup=promo_menu_keyboard(),
    )


@router.message(F.photo, F.caption.regexp(r"(?i)^/promophoto(@\w+)?\s+\S+"))
async def photo_caption_promophoto(message: Message, db: Database) -> None:
    """Фото с подписью «/promophoto КОД»."""
    caption = message.caption or ""
    args = caption.split(maxsplit=1)
    code = normalize_code(args[1] if len(args) > 1 else "")
    if code is None or not message.photo:
        await message.answer("Формат подписи: <code>/promophoto КОД</code>")
        return
    if not await set_promocode_photo(db, code, message.photo[-1].file_id):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Добавил фото промокода", code)
    await message.answer(
        f"📷 Фото прикреплено к <code>{escape(code)}</code>.",
        reply_markup=promo_menu_keyboard(),
    )


@router.message(Command("promoexpire"))
async def cmd_promoexpire(
    message: Message, command: CommandObject, db: Database
) -> None:
    args = (command.args or "").split()
    if len(args) < 2:
        await message.answer(
            "Формат: <code>/promoexpire КОД 7</code> (дней), "
            "<code>/promoexpire КОД 31.12.2026</code> или "
            "<code>/promoexpire КОД off</code> — снять срок."
        )
        return

    code = normalize_code(args[0])
    if code is None:
        await message.answer("❌ Проверьте код промокода.")
        return

    raw = args[1].strip().lower()
    if raw in {"off", "0", "нет", "снять"}:
        expires: datetime | None = None
    elif raw.isdigit():
        days = int(raw)
        if not 1 <= days <= 3650:
            await message.answer("❌ Срок — от 1 до 3650 дней.")
            return
        expires = now() + timedelta(days=days)
    else:
        expires = parse_expiry(raw)
        if expires is None:
            await message.answer(
                "❌ Не понял срок. Дни (7), дата (31.12.2026) или off."
            )
            return
        if expires <= now():
            await message.answer("❌ Эта дата уже прошла — промокод сразу станет недействительным.")
            return

    if not await set_promocode_expiry(db, code, expires):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return

    await log_admin(
        db,
        message.from_user.id,
        "Изменил срок промокода",
        f"{code}: {format_dt(expires) if expires else 'без срока'}",
    )
    if expires is None:
        await message.answer(
            f"✅ С <code>{escape(code)}</code> снят срок действия.",
            reply_markup=promo_menu_keyboard(),
        )
    else:
        await message.answer(
            f"⏳ <code>{escape(code)}</code> действует до <b>{format_dt(expires)}</b> UTC.",
            reply_markup=promo_menu_keyboard(),
        )


@router.message(Command("promos"))
async def cmd_promos(message: Message, db: Database) -> None:
    await message.answer(
        render_promo_panel(await list_promocodes(db)),
        reply_markup=promo_menu_keyboard(),
    )


@router.message(Command("stoppromo"))
async def cmd_stoppromo(
    message: Message, command: CommandObject, db: Database
) -> None:
    """Выключает промокод, сохраняя его историю активаций."""
    code = normalize_code(command.args or "")
    if code is None:
        await message.answer("Формат: <code>/stoppromo КОД</code>")
        return
    if not await deactivate_promocode(db, code):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Выключил промокод", code)
    await message.answer(
        f"⛔️ Промокод <code>{escape(code)}</code> выключен.\n"
        "История активаций сохранена, вернуть код можно повторным включением в БД.",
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
    if not await delete_promocode(db, code):
        await message.answer(f"❌ Промокод <code>{escape(code)}</code> не найден.")
        return
    await log_admin(db, message.from_user.id, "Удалил промокод", code)
    await message.answer(
        f"🗑 Промокод <code>{escape(code)}</code> полностью удалён.\n"
        "Уже активированные награды остаются у игроков."
    )
