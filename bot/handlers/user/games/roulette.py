"""Рулетка: открытие раунда, ставки, вращение и выплаты."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
import time

from aiogram import F, Router
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
)
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bot.config import get_settings
from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import (
    get_roulette_bets,
    get_roulette_history,
    get_user,
    increment_game_stats,
    save_roulette_bets,
    save_roulette_result,
)
from bot.keyboards.games import roulette_open_keyboard, roulette_panel_keyboard
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.roulette import (
    COLOR_EMOJI,
    COLOR_LABEL,
    SLOT_COUNT,
    Bet,
    BetKind,
    BetSpec,
    RouletteManager,
    RouletteRound,
    bets_from_json,
    bets_to_json,
    parse_bet,
    roulette_color,
    spin_wheel,
)
from bot.services.settings import KEY_ROULETTE, SettingsService
from bot.utils.filters import TextIn
from bot.utils.hints import funds_hint
from bot.utils.text import coins, fmt_amount, mention

logger = logging.getLogger(__name__)

router = Router(name="user:roulette")

START_WORDS = {"рулетка", "руля", "колесо", "/roulette"}
SPIN_WORDS = {"го", "крутить", "вертеть", "go", "/go", "/spin"}
BETS_WORDS = {"ставки", "банк", "/bets"}
CANCEL_WORDS = {"отмена", "отменить", "/cancelbet", "отмена ставки"}
DOUBLE_WORDS = {"удвоить", "х2", "x2", "/double"}
REPEAT_WORDS = {"повторить", "повтор", "/repeat"}

SPIN_DELAY = 1.7

# Авто-открытие нового раунда после сыгранного: только в группах, не в личке.
AUTO_OPEN_CHAT_TYPES = {"group", "supergroup"}
RESULT_DEDUP_TTL = 600.0

# Кадры анимации колеса: за сколько слотов сдвигается лента за кадр.
# Чем ближе к остановке, тем медленнее идёт прокрутка.
WHEEL_FRAME_STEPS = (2, 3, 4, 5, 6, 7, 8, 9)
WHEEL_CELL = 4

# (чат, id раунда) → время отправки результата. Нужен, потому что правка
# сообщения может примениться в Telegram, а ответ потеряться в сети: без
# такого флага бот отправил бы тот же результат вторым сообщением.
_SENT_RESULTS: dict[tuple[int, str], float] = {}

# Кто уже видел полную справку: её показываем один раз, дальше — короткую
# карточку, чтобы каждый раунд не превращал чат в стену текста.
_RULES_SEEN: set[int] = set()

# Ответы на действия живут 5 секунд и удаляются сами, чтобы чат не засорялся.
EPHEMERAL_TTL = 5.0
# Антиспам: по умолчанию между действиями одного игрока в чате — пауза
# 5 секунд. Значение меняется в админке (0 — пауза выключена).
DEFAULT_ACTION_COOLDOWN = 5.0
# Через сколько секунд запись о действии можно выбросить из памяти.
_ACTION_TTL = 60.0

# (чат, игрок) → время последнего действия.
_LAST_ACTION: dict[tuple[int, int], float] = {}
_DELETE_TASKS: set[asyncio.Task] = set()


def _cooldown_left(
    chat_id: int, user_id: int, cooldown: float = DEFAULT_ACTION_COOLDOWN
) -> float | None:
    """Сколько секунд ещё ждать. None — можно действовать."""
    if cooldown <= 0:
        return None
    last = _LAST_ACTION.get((chat_id, user_id))
    if last is None:
        return None
    left = cooldown - (time.monotonic() - last)
    return left if left > 0 else None


def _mark_action(chat_id: int, user_id: int) -> None:
    timestamp = time.monotonic()
    _LAST_ACTION[(chat_id, user_id)] = timestamp
    if len(_LAST_ACTION) > 50_000:
        for key, seen_at in list(_LAST_ACTION.items()):
            if timestamp - seen_at > _ACTION_TTL:
                _LAST_ACTION.pop(key, None)


def _schedule_delete(sent: Message, delay: float | None = None) -> None:
    """Удаляет сообщение бота через delay секунд (ошибки — в лог)."""
    if delay is None:
        delay = EPHEMERAL_TTL

    async def job() -> None:
        await asyncio.sleep(delay)
        with contextlib.suppress(TelegramAPIError):
            await sent.delete()

    task = asyncio.create_task(job())
    _DELETE_TASKS.add(task)
    task.add_done_callback(_DELETE_TASKS.discard)


async def _send_temp(
    message: Message,
    text: str,
    markup: InlineKeyboardMarkup | None = None,
    *,
    reply: bool = False,
) -> Message | None:
    """Отправляет ответ и удаляет его через 5 секунд.

    Сообщения с кнопками не удаляем: ими ещё нужно пользоваться.
    """
    try:
        sent = (
            await message.reply(text, reply_markup=markup)
            if reply
            else await message.answer(text, reply_markup=markup)
        )
    except TelegramAPIError:
        logger.exception("Не удалось ответить в чат %s", message.chat.id)
        return None
    if markup is None:
        _schedule_delete(sent)
    return sent


async def _cooldown_reply(
    message: Message, user: User, settings_service: SettingsService
) -> bool:
    """True — действие заблокировано паузой, игроку уже сказали подождать."""
    left = _cooldown_left(
        message.chat.id, user.id, settings_service.roulette_cooldown
    )
    if left is None:
        _mark_action(message.chat.id, user.id)
        return False
    await _send_temp(
        message,
        f"⏳ Не так быстро — подождите <b>{math.ceil(left)}</b> с.",
        reply=True,
    )
    return True

HELP_LINES = (
    "🎡 <b>Рулетка</b> — ставки пишутся, пока раунд открыт.\n\n"
    "<code>100 к</code> — красное ×2 · <code>100 ч</code> — чёрное ×2\n"
    "<code>100 з</code> — зеро ×12 · <code>100 7</code> — число ×12\n"
    "<code>100 3-8</code> — диапазон (края входят)\n"
    "<code>100 1-2</code> — два числа (края входят)\n"
    "<code>ва-банк к</code> — всё на исход\n\n"
    "<b>рулетка</b> — открыть · <b>го</b> — крутить · <b>ставки</b> — список\n"
    "<b>отмена</b> — снять · <b>повторить</b> — прошлые · <b>удвоить</b> — ×2\n\n"
    "В личке всё то же — кнопками."
)


async def _refund(
    economy: EconomyService, user_id: int, amount: int, reason: str
) -> int | None:
    """Возвращает ставку. None — вернуть не удалось (пишем в лог)."""
    try:
        return await economy.change_balance(
            user_id, amount, kind="refund", description=reason
        )
    except Exception:
        logger.exception("Не удалось вернуть ставку %s игроку %s", amount, user_id)
        return None


async def _refund_round(
    economy: EconomyService, round_: RouletteRound, reason: str
) -> None:
    for bets in round_.bets.values():
        for bet in bets:
            await _refund(economy, bet.user_id, bet.amount, reason)


async def _refund_unsettled(
    economy: EconomyService,
    round_: RouletteRound,
    settled: set[int],
    reason: str,
) -> int:
    """Возвращает ставки тем, кому ещё не выплатили. Возвращает сумму возврата."""
    refunded = 0
    for user_id, bets in round_.bets.items():
        if user_id in settled:
            continue
        amount = sum(bet.amount for bet in bets)
        if amount <= 0:
            continue
        if await _refund(economy, user_id, amount, reason) is not None:
            refunded += amount
    return refunded


class BetIntent(BaseFilter):
    """Сообщение похоже на ставку и в чате открыт раунд."""

    async def __call__(
        self, message: Message, roulette: RouletteManager
    ) -> bool | dict[str, BetSpec]:
        if message.chat.type == "channel" or not message.text:
            return False
        if roulette.get(message.chat.id) is None:
            return False
        spec = parse_bet(message.text, 1)
        if spec is None:
            return False
        return {"bet_spec": spec}


def _render_user_bets(round_: RouletteRound) -> str:
    if not round_.bets:
        return "Пока никто не поставил. Сделайте первую ставку!"
    lines = ["🎟 <b>Текущие ставки</b>", ""]
    for user_id, bets in round_.bets.items():
        for bet in bets:
            lines.append(
                f"{mention(bet.user_id, bet.name)} — "
                f"<b>{fmt_amount(bet.amount)}</b> на {bet.label}"
            )
    lines.append("")
    lines.append(
        f"💰 Банк раунда: <b>{coins(round_.total_pot)}</b> · "
        f"ставок: {round_.bets_count}"
    )
    return "\n".join(lines)


def _wheel_strip(center: int, highlight: int | None = None) -> str:
    """Лента колеса: пять чисел вокруг указателя и сам указатель.

    Строки выровнены моноширинным шрифтом, поэтому указатель стоит ровно
    под центральным числом.
    """
    cells = []
    for shift in range(-2, 3):
        number = (center + shift) % SLOT_COUNT
        text = f"[{number}]" if number == highlight else str(number)
        cells.append(f"{text:^{WHEEL_CELL}}")
    pointer_col = 2 * (WHEEL_CELL + 1) + (WHEEL_CELL - 1) // 2
    return " ".join(cells) + "\n" + " " * pointer_col + "▲"


def _wheel_preview(result: int) -> str:
    return _wheel_strip(result, highlight=result)


def _wheel_frame(center: int) -> str:
    return (
        "🎡 <b>Колесо крутится…</b>\n\n"
        f"<code>{_wheel_strip(center)}</code>"
    )


async def _animate_wheel(spinner: Message, result: int) -> None:
    """Прокручивает ленту колеса и останавливает её на выпавшем числе.

    Анимация — это правки одного сообщения, поэтому в чате не появляется
    лишних сообщений. Любая ошибка правки не мешает показать результат:
    выплаты и финальный текст идут отдельно.
    """
    total_steps = sum(WHEEL_FRAME_STEPS)
    offset = (result - total_steps) % SLOT_COUNT
    weights = [1 + index * 0.3 for index in range(len(WHEEL_FRAME_STEPS))]
    total_weight = sum(weights)

    for step, weight in zip(WHEEL_FRAME_STEPS, weights):
        offset = (offset + step) % SLOT_COUNT
        with contextlib.suppress(TelegramAPIError):
            await spinner.edit_text(_wheel_frame(offset))
        await asyncio.sleep(SPIN_DELAY * weight / total_weight)


def render_result(
    *,
    result: int,
    round_: RouletteRound,
    outcomes: list[tuple[int, str, int, int]],
    total_paid: int,
) -> str:
    """outcomes: (user_id, name, payout, staked)."""
    color = roulette_color(result)
    color_label = COLOR_LABEL[color]
    lines = [
        "🎡 <b>Колесо остановилось!</b>",
        "",
        f"{COLOR_EMOJI[color]} Выпало: <b>{result}</b> — {color_label}",
        f"<code>{_wheel_preview(result)}</code>",
        "",
    ]

    winners = [item for item in outcomes if item[2] > 0]
    if winners:
        lines.append("💰 <b>Выигрыши</b>")
        winners.sort(key=lambda item: item[2], reverse=True)
        for user_id, name, payout, staked in winners[:20]:
            net = payout - staked
            # Ставка остаётся в строке выигрыша: по ней видно, сколько было
            # поставлено и сколько пришло сверху, даже если сообщение об
            # принятой ставке уже удалилось.
            lines.append(
                f"• {mention(user_id, name)} — ставка "
                f"{fmt_amount(staked)} → <b>+{fmt_amount(payout)}</b> "
                f"({'+' if net >= 0 else ''}{fmt_amount(net)})"
            )
        if len(winners) > 20:
            lines.append(f"…и ещё {len(winners) - 20}")
    else:
        lines.append("😔 Победителей нет.")

    losers = len([item for item in outcomes if item[2] == 0])
    lines.extend(
        [
            "",
            f"🎟 Ставок: {round_.bets_count} · 💰 Банк: {fmt_amount(round_.total_pot)} · "
            f"💸 Выплачено: {fmt_amount(total_paid)}",
        ]
    )
    if losers:
        lines.append(f"😔 Без выигрыша: {losers}")
    lines.extend(["", "Напишите <b>рулетка</b>, чтобы сыграть снова."])
    return "\n".join(lines)


_ROUND_CLOSED_TEXT = (
    "🎡 Раунд не открыт.\n\n"
    "Откройте раунд кнопкой ниже — или напишите «рулетка»."
)


def _quick_amounts(min_bet: int) -> list[int]:
    """Две ставки-кнопки: минимальная и в десять раз больше."""
    base = max(1, min_bet)
    return [base, base * 10]


def _already_open_text(round_: RouletteRound, user: User) -> str:
    """Карточка уже открытого раунда: новый раунд не создаётся."""
    own = sum(bet.amount for bet in round_.user_bets(user.id))
    lines = [
        "🎡 <b>Рулетка уже запущена!</b>",
        "",
        "Второй раунд не создаётся — игра идёт в текущем раунде.",
        "Новая рулетка начнётся после этого раунда.",
        "",
        "А пока делайте ставки: <code>100 к</code> · <code>100 ч</code> · "
        "<code>100 з</code> · <code>100 7</code>.",
        "",
        f"🎟 Ставок: {round_.bets_count} · "
        f"💰 Банк: {fmt_amount(round_.total_pot)} 🪙",
        f"Ваши ставки: <b>{fmt_amount(own)}</b> 🪙 · "
        f"баланс: <b>{coins(user.balance)}</b>",
        "",
        "Крутить колесо — <b>го</b>.",
    ]
    return "\n".join(lines)


def _short_card(*, balance: int, min_bet: int, private: bool) -> str:
    """Короткая карточка раунда для тех, кто уже знает правила."""
    lines = [
        "🎡 <b>Раунд открыт!</b>",
        "",
        "Ставка: <code>100 к</code> · <code>100 ч</code> · <code>100 з</code> · "
        "<code>100 7</code>",
        "Крутить — <b>го</b> · ставки — <b>ставки</b> · снять — <b>отмена</b>.",
    ]
    if private:
        lines.append("Или кнопками ниже — без набора текста.")
    lines.extend(
        [
            "",
            f"Мин. ставка: {fmt_amount(min_bet)} 🪙 · "
            f"баланс: <b>{coins(balance)}</b>",
        ]
    )
    return "\n".join(lines)


def _panel_text(round_: RouletteRound, user: User, history: list[int] | None = None) -> str:
    """Текст панели раунда в стиле Минирулетки."""
    own = sum(bet.amount for bet in round_.user_bets(user.id))
    lines = [
        "Минирулетка",
        "Угадайте число из:",
        "0💚",
        "1⚫ 2🔴 3⚫ 4🔴 5⚫ 6🔴",
        "7⚫ 8🔴 9⚫ 10🔴 11⚫ 12🔴",
        "Ставки можно текстом:",
        "10 на красное | 5 на 12",
    ]
    if history:
        lines.append(
            " ".join(
                f"{r}{'💚' if r == 0 else '🔴' if r % 2 == 0 else '⚫'}"
                for r in history
            )
        )
    lines.extend(
        [
            "",
            f"💰 Баланс: <b>{coins(user.balance)}</b>",
            f"🎟 Ваши ставки: <b>{fmt_amount(own)}</b> 🪙",
            (
                f"🎯 Банк раунда: {fmt_amount(round_.total_pot)} 🪙 · "
                f"ставок: {round_.bets_count}"
            ),
            "",
            "Жмите кнопку — ставка спишется сразу. Запуск — «🎡 КРУТИТЬ».",
        ]
    )
    return "\n".join(lines)


async def _show_panel(
    message: Message,
    user: User,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database | None = None,
) -> None:
    """Показывает пульт рулетки, обновляя сообщение на месте."""
    round_ = roulette.get(message.chat.id)
    if round_ is None:
        with contextlib.suppress(TelegramAPIError):
            await message.edit_text(
                "🎡 Раунд завершён.\n\nОткройте новый — кнопка ниже.",
                reply_markup=roulette_open_keyboard(
                    private=message.chat.type == "private"
                ),
            )
        return
    history = await get_roulette_history(db, message.chat.id, 10) if db is not None else []
    text = _panel_text(round_, user, history)
    with contextlib.suppress(TelegramAPIError):
        await message.edit_text(
            text,
            reply_markup=roulette_panel_keyboard(
                _quick_amounts(settings_service.min_bet)
            ),
        )


async def _send_panel(
    message: Message,
    user: User,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database | None = None,
) -> None:
    """Отправляет новое сообщение с пультом раунда."""
    round_ = roulette.get(message.chat.id)
    if round_ is None:
        return
    history = await get_roulette_history(db, message.chat.id, 10) if db is not None else []
    text = _panel_text(round_, user, history)
    with contextlib.suppress(TelegramAPIError):
        await message.answer(
            text,
            reply_markup=roulette_panel_keyboard(
                _quick_amounts(settings_service.min_bet)
            ),
        )


@router.message(Command("roulette"))
@router.message(TextIn(START_WORDS))
async def open_round(
    message: Message,
    user: User,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database | None = None,
) -> None:
    if not settings_service.game_enabled(KEY_ROULETTE):
        await message.reply("⛔️ Рулетка временно отключена администратором.")
        return

    private = message.chat.type == "private"
    # Новый раунд поверх незавершённого запрещён: пока крутится колесо,
    # ставки старого раунда ещё не рассчитаны.
    if roulette.spin_in_progress(message.chat.id):
        await message.reply(
            "🎡 Предыдущий раунд ещё завершается — дождитесь результата."
        )
        return
    existing = roulette.get(message.chat.id)
    if existing is not None:
        if existing.spinning:
            await message.reply("🎡 Колесо уже крутится — дождитесь результата.")
            return
        await message.reply(
            _already_open_text(existing, user),
            reply_markup=roulette_open_keyboard(private=private),
        )
        return
    roulette.start(message.chat.id)
    await _send_panel(message, user, roulette, settings_service, db)
    return


async def _apply_bet(
    *,
    chat_id: int,
    user: User,
    spec: BetSpec,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    in_private: bool = False,
) -> tuple[bool, str, InlineKeyboardMarkup | None]:
    """Ставит ставку и возвращает (успех, текст, клавиатура).

    Один код для ставок текстом и кнопками: иначе кнопочный путь начал бы
    жить своей жизнью и разошёлся с проверками текстового.
    """
    round_ = roulette.get(chat_id)
    if round_ is None:
        return False, "", None
    if round_.spinning:
        return False, "🎡 Колесо уже крутится — дождитесь результата.", None

    if not settings_service.game_enabled(KEY_ROULETTE):
        return False, "⛔️ Рулетка отключена.", None

    amount = user.balance if spec.all_in else spec.amount
    if spec.all_in and amount <= 0:
        return (
            False,
            "❌ Ва-банк невозможен: на балансе нет монет.",
            roulette_open_keyboard(private=in_private),
        )

    if amount < settings_service.min_bet:
        return (
            False,
            f"❌ Минимальная ставка — {fmt_amount(settings_service.min_bet)} 🪙.",
            None,
        )

    def short_funds(balance: int, required: int) -> tuple[str, InlineKeyboardMarkup | None]:
        return funds_hint(
            balance=balance,
            required=required,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=in_private,
        )

    if user.balance < amount:
        text, markup = short_funds(user.balance, amount)
        return False, text, markup

    effective = BetSpec(
        amount=amount,
        kind=spec.kind,
        number=spec.number,
        all_in=spec.all_in,
        low=spec.low,
        high=spec.high,
    )
    try:
        new_balance = await economy.change_balance(
            user.id,
            -amount,
            kind="bet",
            description=f"Рулетка: {amount} на {effective.label}",
        )
    except InsufficientFunds as exc:
        text, markup = short_funds(exc.balance, exc.required)
        return False, text, markup

    # Между проверкой и списанием раунд мог закрыться (janitor, вращение)
    # или игру могли отключить в админке — тогда ставка не должна сгорать.
    if roulette.get(chat_id) is not round_ or round_.spinning:
        await _refund(economy, user.id, amount, "Рулетка: ставка возвращена (раунд закрыт)")
        return False, "↩️ Раунд уже закрыт — ставка возвращена.", None
    if not settings_service.game_enabled(KEY_ROULETTE):
        await _refund(economy, user.id, amount, "Рулетка: ставка возвращена (игра отключена)")
        return False, "⛔️ Рулетка отключена — ставка возвращена.", None

    bet = Bet.from_spec(user.id, user.first_name or str(user.id), effective)
    round_.add(bet)

    user_total = sum(item.amount for item in round_.user_bets(user.id))
    prefix = "🔥 <b>Ва-банк!</b> " if spec.all_in else ""
    text = (
        f"{prefix}✅ <b>Ставка принята:</b> {fmt_amount(bet.amount)} на {bet.label}\n"
        f"🎟 Ваши ставки в раунде: {fmt_amount(user_total)} · "
        f"баланс: <b>{coins(new_balance)}</b>\n"
        "Запустить колесо: <b>го</b>"
    )
    return True, text, None


@router.message(BetIntent())
async def place_bet(
    message: Message,
    user: User,
    bet_spec: BetSpec,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    *,
    skip_cooldown: bool = False,
) -> None:
    if roulette.get(message.chat.id) is None:
        return
    if not skip_cooldown and await _cooldown_reply(message, user, settings_service):
        return
    ok, text, markup = await _apply_bet(
        chat_id=message.chat.id,
        user=user,
        spec=bet_spec,
        roulette=roulette,
        economy=economy,
        settings_service=settings_service,
        in_private=message.chat.type == "private",
    )
    if text:
        await _send_temp(message, text, markup, reply=True)


@router.message(TextIn(BETS_WORDS))
async def show_bets(message: Message, roulette: RouletteManager) -> None:
    round_ = roulette.get(message.chat.id)
    if round_ is None:
        await message.reply(
            _ROUND_CLOSED_TEXT,
            reply_markup=roulette_open_keyboard(
                private=message.chat.type == "private"
            ),
        )
        return
    await _send_temp(message, _render_user_bets(round_), reply=True)


@router.message(TextIn(CANCEL_WORDS))
async def cancel_bets(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    *,
    skip_cooldown: bool = False,
) -> None:
    if not skip_cooldown and await _cooldown_reply(message, user, settings_service):
        return
    round_ = roulette.get(message.chat.id)
    if round_ is None:
        await message.reply(
            _ROUND_CLOSED_TEXT,
            reply_markup=roulette_open_keyboard(
                private=message.chat.type == "private"
            ),
        )
        return
    if round_.spinning:
        await _send_temp(
            message, "🎡 Колесо крутится — отменить ставки нельзя.", reply=True
        )
        return
    bets = round_.remove_user(user.id)
    if not bets:
        await _send_temp(message, "У вас нет ставок в этом раунде.", reply=True)
        return

    refund = sum(bet.amount for bet in bets)
    try:
        balance = await economy.change_balance(
            user.id, refund, kind="refund", description="Рулетка: отмена ставок"
        )
    except Exception:
        logger.exception("Не удалось вернуть ставки %s", user.id)
        balance = user.balance

    await _send_temp(
        message,
        f"↩️ Ставки отменены. Возвращено <b>{fmt_amount(refund)}</b> 🪙\n"
        f"💰 Баланс: <b>{coins(balance)}</b>",
        reply=True,
    )


@router.message(TextIn(DOUBLE_WORDS))
async def double_bets(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    *,
    skip_cooldown: bool = False,
) -> None:
    if not skip_cooldown and await _cooldown_reply(message, user, settings_service):
        return
    private = message.chat.type == "private"
    round_ = roulette.get(message.chat.id)
    if round_ is None:
        await message.reply(
            _ROUND_CLOSED_TEXT, reply_markup=roulette_open_keyboard(private=private)
        )
        return
    if round_.spinning:
        await _send_temp(
            message, "🎡 Колесо крутится — удвоить ставки нельзя.", reply=True
        )
        return
    if not settings_service.game_enabled(KEY_ROULETTE):
        await _send_temp(message, "⛔️ Рулетка отключена.", reply=True)
        return

    bets = round_.user_bets(user.id)
    if not bets:
        await _send_temp(message, "Сначала сделайте ставку.", reply=True)
        return

    total = sum(bet.amount for bet in bets)
    if user.balance < total:
        text, markup = funds_hint(
            balance=user.balance,
            required=total,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=private,
        )
        await message.reply(text, reply_markup=markup)
        return

    try:
        balance = await economy.change_balance(
            user.id, -total, kind="bet", description="Рулетка: удвоение ставок"
        )
    except InsufficientFunds as exc:
        text, markup = funds_hint(
            balance=exc.balance,
            required=exc.required,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=private,
        )
        await message.reply(text, reply_markup=markup)
        return

    if roulette.get(message.chat.id) is not round_ or round_.spinning:
        await _refund(economy, user.id, total, "Рулетка: удвоение возвращено (раунд закрыт)")
        await _send_temp(message, "↩️ Раунд уже закрыт — монеты возвращены.", reply=True)
        return

    round_.bets[user.id] = bets + [
        Bet.from_spec(bet.user_id, bet.name, bet.spec) for bet in bets
    ]
    await _send_temp(
        message,
        f"✖️2 Ставки удвоены на <b>{fmt_amount(total)}</b> 🪙\n"
        f"💰 Баланс: <b>{coins(balance)}</b>",
        reply=True,
    )


@router.message(TextIn(REPEAT_WORDS))
async def repeat_bets(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
    db: Database,
    *,
    skip_cooldown: bool = False,
) -> None:
    if not skip_cooldown and await _cooldown_reply(message, user, settings_service):
        return
    if not settings_service.game_enabled(KEY_ROULETTE):
        await _send_temp(message, "⛔️ Рулетка отключена.", reply=True)
        return

    if roulette.spin_in_progress(message.chat.id):
        await _send_temp(
            message, "🎡 Колесо крутится — дождитесь результата.", reply=True
        )
        return
    round_ = roulette.get(message.chat.id)

    previous = roulette.last_bets(message.chat.id, user.id)
    if not previous:
        previous = await _load_last_bets(db, roulette, message.chat.id, user.id)
    if not previous:
        await _send_temp(
            message, "Нет ставок из прошлого раунда для повтора.", reply=True
        )
        return

    # Раунд сам не открывается: если его нет, «повторить» создаёт раунд
    # и сразу ставит в него прошлые ставки игрока.
    opened = round_ is None
    if round_ is None:
        round_ = roulette.start(message.chat.id)

    total = sum(bet.amount for bet in previous)
    private = message.chat.type == "private"
    if user.balance < total:
        text, markup = funds_hint(
            balance=user.balance,
            required=total,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=private,
        )
        await message.reply(text, reply_markup=markup)
        return

    try:
        balance = await economy.change_balance(
            user.id, -total, kind="bet", description="Рулетка: повтор ставок"
        )
    except InsufficientFunds as exc:
        text, markup = funds_hint(
            balance=exc.balance,
            required=exc.required,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=private,
        )
        await message.reply(text, reply_markup=markup)
        return

    if roulette.get(message.chat.id) is not round_ or round_.spinning:
        await _refund(economy, user.id, total, "Рулетка: повтор возвращён (раунд закрыт)")
        await _send_temp(message, "↩️ Раунд уже закрыт — монеты возвращены.", reply=True)
        return

    for bet in previous:
        round_.add(Bet.from_spec(user.id, user.first_name or str(user.id), bet.spec))

    lines = [f"🔁 Повторено ставок на <b>{fmt_amount(total)}</b> 🪙"]
    if opened:
        lines.append("🎡 Раунд открыт — запускайте колесо командой <b>го</b>.")
    lines.append(f"💰 Баланс: <b>{coins(balance)}</b>")
    await _send_temp(message, "\n".join(lines), reply=True)


async def _remember_round_bets(
    db: Database, chat_id: int, round_: RouletteRound
) -> None:
    """Сохраняет ставки раунда в БД — «повторить» работает и после перезапуска."""
    try:
        await save_roulette_bets(db, chat_id, bets_to_json(round_.bets))
    except Exception:
        logger.exception("Не удалось сохранить ставки раунда в чате %s", chat_id)


async def _load_last_bets(
    db: Database, roulette: RouletteManager, chat_id: int, user_id: int
) -> list[Bet]:
    """Достаёт прошлые ставки из БД, если в памяти их нет (бот перезапускался)."""
    try:
        payload = await get_roulette_bets(db, chat_id)
        if not payload:
            return []
        roulette.remember(chat_id, bets_from_json(payload))
    except Exception:
        logger.exception("Не удалось прочитать прошлые ставки чата %s", chat_id)
        return []
    return roulette.last_bets(chat_id, user_id)


async def _auto_open_round(
    message: Message,
    roulette: RouletteManager,
    settings_service: SettingsService,
    db: Database | None = None,
) -> None:
    """Открывает новый раунд после сыгранного — только в группах.

    В личке с ботом раунд открывается только по команде «рулетка».
    """
    if message.chat.type not in AUTO_OPEN_CHAT_TYPES:
        return
    chat_id = message.chat.id
    if not settings_service.game_enabled(KEY_ROULETTE):
        return
    if roulette.get(chat_id) is not None or roulette.spin_in_progress(chat_id):
        return
    roulette.start(chat_id)
    if db is not None:
        user = await get_user(db, message.from_user.id) if message.from_user else None
        if user is not None:
            await _send_panel(message, user, roulette, settings_service, db)
            return
    with contextlib.suppress(TelegramAPIError):
        await message.answer(
            "🎡 <b>Новый раунд открыт автоматически!</b>\n\n"
            f"Минимальная ставка: {fmt_amount(settings_service.min_bet)} 🪙, "
            "максимума нет.\n"
            "Делайте ставки и пишите <b>го</b>.\n"
            "Свои прошлые ставки можно повторить словом <b>повторить</b>."
        )


def _mark_result_sent(chat_id: int, round_: RouletteRound) -> None:
    """Фиксирует, что результат раунда уже показан в чате."""
    round_.result_sent = True
    timestamp = time.monotonic()
    _SENT_RESULTS[(chat_id, round_.round_id)] = timestamp
    for key, sent_at in list(_SENT_RESULTS.items()):
        if timestamp - sent_at > RESULT_DEDUP_TTL:
            _SENT_RESULTS.pop(key, None)


async def _deliver_result(
    *,
    spinner: Message,
    message: Message,
    text: str,
    chat_id: int,
    round_: RouletteRound,
) -> None:
    """Показывает результат раунда ровно один раз.

    Правка сообщения идемпотентна: ответ Telegram «message is not modified»
    означает, что результат уже на экране. Новое сообщение отправляется
    только если правка точно не удалась, и флаг отправки не даёт продублировать
    результат (например, при повторном «го» по тому же раунду).
    """
    key = (chat_id, round_.round_id)
    if round_.result_sent or key in _SENT_RESULTS:
        logger.info(
            "Результат раунда %s в чате %s уже отправлен — дубль пропущен",
            round_.round_id,
            chat_id,
        )
        return

    for attempt in (0, 1):
        try:
            await spinner.edit_text(text)
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                _mark_result_sent(chat_id, round_)
                return
            break
        except TelegramAPIError:
            # Сеть/таймаут: правка могла уже примениться, поэтому повторяем её,
            # а не шлём сразу новое сообщение.
            if attempt == 0:
                await asyncio.sleep(0.5)
                continue
            break
        else:
            _mark_result_sent(chat_id, round_)
            return

    try:
        await message.reply(text)
    except TelegramAPIError:
        logger.exception("Не удалось отправить результат рулетки в чат %s", chat_id)
        return
    _mark_result_sent(chat_id, round_)


@router.message(Command("go", "spin"))
@router.message(TextIn(SPIN_WORDS))
async def spin(
    message: Message,
    user: User,
    roulette: RouletteManager,
    economy: EconomyService,
    db: Database,
    settings_service: SettingsService,
    *,
    skip_cooldown: bool = False,
) -> None:
    chat_id = message.chat.id
    if not skip_cooldown and await _cooldown_reply(message, user, settings_service):
        return
    if roulette.get(chat_id) is None:
        await message.reply(
            _ROUND_CLOSED_TEXT,
            reply_markup=roulette_open_keyboard(
                private=message.chat.type == "private"
            ),
        )
        return

    # Второй круг поверх незавершённого запрещён: иначе два расчёта
    # одного раунда могли бы выдать результат дважды.
    if roulette.spin_in_progress(chat_id):
        await _send_temp(
            message, "🎡 Раунд уже завершается — дождитесь результата.", reply=True
        )
        return

    lock = roulette.spin_lock(chat_id)
    async with lock:
        round_ = roulette.get(chat_id)
        if round_ is None or round_.spinning:
            return
        # Раньше «го» мог написать любой участник чата — даже тот, кто не
        # поставил ни монеты, и тем самым решал за всех, когда крутить.
        if not round_.user_bets(user.id) and user.id not in get_settings().admin_ids:
            await _send_temp(
                message,
                "🎡 Колесо запускает тот, кто сделал ставку в этом раунде.\n"
                "Поставьте свою ставку — и запускайте.",
                reply=True,
            )
            return
        if not round_.bets:
            await _send_temp(
                message,
                "В раунде пока нет ставок. Сделайте ставку и запускайте снова.",
                reply=True,
            )
            return

        # Игру могли выключить в админке уже после ставок: не крутим колесо,
        # а возвращаем все ставки, чтобы монеты не сгорали.
        if not settings_service.game_enabled(KEY_ROULETTE):
            roulette.finish(chat_id)
            await _refund_round(economy, round_, "Рулетка: игра отключена, ставка возвращена")
            await _send_temp(
                message,
                "⛔️ Рулетка отключена администратором — все ставки возвращены.",
                reply=True,
            )
            return

        round_.spinning = True
        round_.spin_started_at = time.monotonic()
        spinner = await message.reply("🎡 <b>Колесо крутится…</b>")

        settled: set[int] = set()
        text = ""
        try:
            result = spin_wheel()
            await _animate_wheel(spinner, result)

            outcomes: list[tuple[int, str, int, int]] = []
            total_paid = 0

            for user_id, bets in round_.bets.items():
                payout = sum(bet.payout(result) for bet in bets)
                staked = sum(bet.amount for bet in bets)
                outcomes.append((user_id, bets[0].name, payout, staked))

                if payout:
                    try:
                        await economy.change_balance(
                            user_id,
                            payout,
                            kind="game_win",
                            description=f"Рулетка: выигрыш на {result}",
                        )
                    except Exception:
                        # Выплата не прошла — ставка вернётся выше по стеку.
                        logger.exception(
                            "Ошибка выплаты в рулетке игроку %s", user_id
                        )
                        continue
                    total_paid += payout

                settled.add(user_id)

                try:
                    await increment_game_stats(
                        db, user_id, won=payout > staked, draw=payout == staked
                    )
                except Exception:
                    logger.exception("Не удалось обновить статистику %s", user_id)

            text = render_result(
                result=result, round_=round_, outcomes=outcomes, total_paid=total_paid
            )
            round_.settled = True
        except asyncio.CancelledError:
            # Бота останавливают посреди вращения (SIGTERM, перезапуск, деплой):
            # невыплаченные ставки не должны сгорать.
            if roulette.get(chat_id) is round_:
                refunded = await _refund_unsettled(
                    economy,
                    round_,
                    settled,
                    "Рулетка: бот остановлен, ставка возвращена",
                )
                logger.info(
                    "Вращение прервано в чате %s, возвращено %s", chat_id, refunded
                )
            raise
        except Exception:
            logger.exception("Ошибка вращения рулетки в чате %s", chat_id)
            if roulette.get(chat_id) is round_:
                await _refund_unsettled(
                    economy, round_, settled, "Рулетка: ошибка игры, ставка возвращена"
                )
            with contextlib.suppress(TelegramAPIError):
                await spinner.edit_text(
                    "⚠️ Не удалось доиграть раунд — ставки возвращены."
                )
            return
        finally:
            roulette.finish(chat_id)

        await _remember_round_bets(db, chat_id, round_)
        await _deliver_result(
            spinner=spinner,
            message=message,
            text=text,
            chat_id=chat_id,
            round_=round_,
        )
        with contextlib.suppress(Exception):
            await save_roulette_result(db, chat_id, result)
        await _auto_open_round(message, roulette, settings_service, db)


# --------------------------------------------------------------------------- #
# Пульт рулетки в личке: ставки и управление раундом кнопками
# --------------------------------------------------------------------------- #
_BET_KINDS = {"red": BetKind.RED, "black": BetKind.BLACK, "zero": BetKind.ZERO}


@router.callback_query(F.data == "rl:help")
async def cb_rules(
    callback: CallbackQuery, user: User, settings_service: SettingsService
) -> None:
    """Правила тоже под паузой: иначе ими можно было обходить антиспам."""
    message = callback.message
    if message is None:
        await callback.answer()
        return
    left = _cooldown_left(
        message.chat.id, user.id, settings_service.roulette_cooldown
    )
    if left is not None:
        await callback.answer(f"⏳ Подождите {math.ceil(left)} с", show_alert=True)
        return
    _mark_action(message.chat.id, user.id)
    await message.answer(HELP_LINES)
    await callback.answer()


@router.callback_query(F.data.startswith("rl:"))
async def roulette_panel(
    callback: CallbackQuery,
    user: User,
    db: Database,
    roulette: RouletteManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    message = callback.message
    if message is None:
        await callback.answer()
        return
    if not settings_service.game_enabled(KEY_ROULETTE):
        await callback.answer("⛔️ Рулетка отключена", show_alert=True)
        return

    chat_id = message.chat.id
    action, _, rest = (callback.data or "")[3:].partition(":")

    # Антиспам: между нажатиями кнопок — пауза из настроек (по умолчанию 5 с).
    left = _cooldown_left(chat_id, user.id, settings_service.roulette_cooldown)
    if left is not None:
        await callback.answer(
            f"⏳ Подождите {math.ceil(left)} с", show_alert=True
        )
        return
    _mark_action(chat_id, user.id)
    if action == "open":
        await callback.answer()
        await open_round(message, user, roulette, settings_service, db)
        return
    if action == "spin":
        await callback.answer("🎡 Крутим!")
        await spin(
            message, user, roulette, economy, db, settings_service, skip_cooldown=True
        )
        if message.chat.type == "private":
            fresh = await get_user(db, user.id) or user
            await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "bets":
        round_ = roulette.get(chat_id)
        if round_ is None:
            await callback.answer("Раунд не открыт", show_alert=True)
            return
        await callback.answer()
        await _send_temp(message, _render_user_bets(round_))
        return
    if action == "cancel":
        await callback.answer("↩️ Отменяю")
        await cancel_bets(
            message, user, roulette, economy, settings_service, skip_cooldown=True
        )
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "x2":
        await callback.answer("✖️ Удваиваю")
        await double_bets(
            message, user, roulette, economy, settings_service, skip_cooldown=True
        )
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "repeat":
        await callback.answer("🔁 Повторяю")
        await repeat_bets(
            message, user, roulette, economy, settings_service, db, skip_cooldown=True
        )
        fresh = await get_user(db, user.id) or user
        await _show_panel(message, fresh, roulette, settings_service, db)
        return
    if action == "b":
        parts = rest.split(":")
        spec: BetSpec | None = None
        if parts and parts[0] == "range":
            try:
                low = int(parts[1])
                high = int(parts[2])
                amount = int(parts[3])
            except (IndexError, TypeError, ValueError):
                low = high = amount = 0
            if low >= 1 and high <= 12 and low <= high:
                spec = BetSpec(
                    amount=amount, kind=BetKind.RANGE, low=low, high=high
                )
        else:
            kind = _BET_KINDS.get(parts[0] if parts else "")
            try:
                amount = int(parts[1]) if len(parts) > 1 else 0
            except (TypeError, ValueError):
                kind = None
            if kind is not None:
                spec = BetSpec(amount=amount, kind=kind)
        if spec is None:
            await callback.answer(
                "Кнопка устарела — откройте раунд заново", show_alert=True
            )
            return
        if roulette.get(chat_id) is None:
            await callback.answer("Сначала откройте раунд", show_alert=True)
            await message.answer(
                _ROUND_CLOSED_TEXT,
                reply_markup=roulette_open_keyboard(
                    private=message.chat.type == "private"
                ),
            )
            return

        ok, text, markup = await _apply_bet(
            chat_id=chat_id,
            user=user,
            spec=spec,
            roulette=roulette,
            economy=economy,
            settings_service=settings_service,
            in_private=message.chat.type == "private",
        )
        if ok:
            await callback.answer(f"✅ {fmt_amount(amount)} на {spec.label}")
            fresh = await get_user(db, user.id) or user
            await _show_panel(message, fresh, roulette, settings_service, db)
            return
        first_line = re.sub(r"<[^>]+>", "", text).splitlines()[0] if text else ""
        await callback.answer(first_line[:190] or "Ставка не принята", show_alert=True)
        if text and markup is not None:
            with contextlib.suppress(TelegramAPIError):
                await message.answer(text, reply_markup=markup)
        elif text:
            await _send_temp(message, text)
        return

    await callback.answer()
