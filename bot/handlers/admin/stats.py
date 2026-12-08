"""Статистика бота за период: 24 часа, 7 дней, 30 дней."""

from __future__ import annotations

from datetime import timedelta

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.queries import (
    active_users_since,
    banned_users_count,
    count_users_created_since,
    game_stakes_since,
    players_in_games_since,
    total_balance,
    total_users,
    transaction_totals_since,
)
from bot.handlers.admin.common import admin_router
from bot.keyboards.admin import stats_period_keyboard
from bot.utils.text import fmt_amount, plural, signed_amount
from bot.utils.time import format_dt, now, to_db

router = admin_router("admin:stats")

DEFAULT_PERIOD = 7
PERIOD_TITLES = {1: "24 часа", 7: "7 дней", 30: "30 дней"}


def _period_title(days: int) -> str:
    return PERIOD_TITLES.get(days, PERIOD_TITLES[DEFAULT_PERIOD])


async def build_stats(db: Database, days: int = DEFAULT_PERIOD) -> str:
    if days not in PERIOD_TITLES:
        days = DEFAULT_PERIOD

    since_dt = now() - timedelta(days=days)
    since = to_db(since_dt)

    totals = await transaction_totals_since(db, since)
    bets_count, bets_total = totals.get("bet", (0, 0))
    stakes = -bets_total
    wins = totals.get("game_win", (0, 0))[1]
    refunds = totals.get("refund", (0, 0))[1]

    minted = sum(
        totals.get(kind, (0, 0))[1]
        for kind in ("start", "bonus", "promo", "admin_credit")
    )
    admin_set = totals.get("admin_set", (0, 0))[1]
    if admin_set > 0:
        minted += admin_set
    debited = -totals.get("admin_debit", (0, 0))[1] - min(admin_set, 0)

    net = wins + refunds - stakes
    payout = wins + refunds

    users = await total_users(db)
    new_users = await count_users_created_since(db, since)
    active = await active_users_since(db, since)
    players = await players_in_games_since(db, since)
    banned = await banned_users_count(db)
    money = await total_balance(db)
    games = await game_stakes_since(db, since)

    lines = [
        f"📊 <b>Статистика · {_period_title(days)}</b>",
        f"<i>с {format_dt(since_dt)} UTC</i>",
        "",
        f"👥 Всего игроков: <b>{users}</b> · новых: <b>{new_users}</b>",
        f"🟢 Заходили: <b>{active}</b> · играли: <b>{players}</b>",
        f"🚫 Забанено: <b>{banned}</b>",
        "",
        f"🎲 Ставок: <b>{fmt_amount(bets_count)}</b> "
        f"на <b>{fmt_amount(stakes)}</b> 🪙",
        f"🏆 Выигрыши: <b>{fmt_amount(wins)}</b> 🪙 · "
        f"возвраты: <b>{fmt_amount(refunds)}</b> 🪙",
        f"📈 Итог игроков: <b>{signed_amount(net)}</b> 🪙 · "
        + (f"RTP <b>{payout / stakes * 100:.0f}%</b>" if stakes else "RTP —"),
        "",
        f"🖨 Начислено: <b>{fmt_amount(minted)}</b> 🪙",
        f"🧹 Списано админами: <b>{fmt_amount(debited)}</b> 🪙",
    ]

    lines.extend(["", "🎯 <b>Ставки по играм</b>"])
    if games:
        for name, count, staked in games:
            lines.append(
                f"• {name} — {fmt_amount(count)} "
                f"{plural(count, 'ставка', 'ставки', 'ставок')} "
                f"на {fmt_amount(staked)} 🪙"
            )
    else:
        lines.append("• за период ставок не было")

    lines.extend(
        ["", f"💰 Сейчас в экономике: <b>{fmt_amount(money)}</b> 🪙"]
    )
    return "\n".join(lines)


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    await message.answer(
        await build_stats(db), reply_markup=stats_period_keyboard(DEFAULT_PERIOD)
    )


@router.callback_query(F.data == "adm:stats")
async def cb_stats(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_text(
            await build_stats(db),
            reply_markup=stats_period_keyboard(DEFAULT_PERIOD),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:stats:"))
async def cb_stats_period(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    raw = (callback.data or "").rsplit(":", 1)[-1]
    days = int(raw) if raw.isdigit() else DEFAULT_PERIOD
    if days not in PERIOD_TITLES:
        await callback.answer("Неизвестный период", show_alert=True)
        return
    if callback.message:
        await callback.message.edit_text(
            await build_stats(db, days), reply_markup=stats_period_keyboard(days)
        )
    await callback.answer(f"Период: {_period_title(days)}")
