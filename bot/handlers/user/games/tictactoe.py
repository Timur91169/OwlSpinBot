"""Крестики-нолики 1v1 на монеты."""

from __future__ import annotations

import contextlib
import logging
import re

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from bot.database.database import Database
from bot.database.models import User
from bot.database.queries import increment_game_stats
from bot.keyboards.games import ttt_board_keyboard, ttt_challenge_keyboard
from bot.services.economy import EconomyService, InsufficientFunds
from bot.services.settings import KEY_TICTACTOE, SettingsService
from bot.services.tictactoe import TicTacToeGame, TicTacToeManager
from bot.utils.hints import funds_hint
from bot.utils.text import coins, fmt_amount, mention

logger = logging.getLogger(__name__)

router = Router(name="user:tictactoe")

_STAKE_RE = re.compile(r"^\d{1,19}$")
_SYMBOL = {"X": "❌", "O": "⭕️"}


async def _answer_funds(
    callback: CallbackQuery,
    user: User,
    required: int,
    settings_service: SettingsService,
) -> None:
    """Короткий алерт на кнопке + подробная подсказка сообщением."""
    text, markup = funds_hint(
        balance=user.balance,
        required=required,
        last_bonus_at=user.last_bonus_at,
        daily_bonus=settings_service.daily_bonus,
        in_private=False,
    )
    await callback.answer("Недостаточно монет на ставку", show_alert=True)
    if callback.message:
        with contextlib.suppress(Exception):
            await callback.message.answer(text, reply_markup=markup)


class TicTacToeIntent(BaseFilter):
    """`кн`, `кн 100`, `крестики 100`, `/ttt 100`."""

    _pattern = re.compile(
        r"^(?:/ttt(?:@\w+)?|кн|хн|крестики|нолики)(?:\s+(.+))?$", re.IGNORECASE
    )

    async def __call__(self, message: Message) -> bool | dict[str, str]:
        if not message.text or message.chat.type == "private":
            return False
        match = self._pattern.match(message.text.strip())
        if match is None:
            return False
        return {"ttt_arg": (match.group(1) or "").strip()}


def _render_board_text(game: TicTacToeGame, status: str) -> str:
    rows = []
    for row in range(3):
        cells = game.board[row * 3 : row * 3 + 3]
        rows.append(" ".join(_SYMBOL.get(cell, "▪️") for cell in cells))
    board = "\n".join(rows)
    return (
        "❌⭕️ <b>Крестики-нолики</b>\n"
        f"Ставка: <b>{fmt_amount(game.stake)}</b> 🪙 с каждого\n\n"
        f"{mention(game.player_x, game.player_x_name)} ❌ vs "
        f"{mention(int(game.player_o), game.player_o_name or '')} ⭕️\n\n"
        f"<pre>{board}</pre>\n\n{status}"
    )


@router.message(TicTacToeIntent())
async def create_game(
    message: Message,
    user: User,
    ttt_arg: str,
    tictactoe: TicTacToeManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    if not settings_service.game_enabled(KEY_TICTACTOE):
        await message.reply("⛔️ Крестики-нолики временно отключены.")
        return

    if not ttt_arg or not _STAKE_RE.match(ttt_arg):
        await message.reply(
            "❌⭕️ <b>Крестики-нолики 1 на 1</b>\n\n"
            "Формат: <code>кн 100</code>\n"
            f"Минимальная ставка: {fmt_amount(settings_service.min_bet)} 🪙 "
            "(максимум не ограничен)"
        )
        return

    stake = int(ttt_arg)
    if stake < settings_service.min_bet:
        await message.reply(
            f"❌ Минимальная ставка — {fmt_amount(settings_service.min_bet)} 🪙."
        )
        return
    if user.balance < stake:
        text, markup = funds_hint(
            balance=user.balance,
            required=stake,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=False,
        )
        await message.reply(text, reply_markup=markup)
        return

    try:
        await economy.change_balance(
            user.id,
            -stake,
            kind="bet",
            description=f"Крестики-нолики: ставка {stake}",
        )
    except InsufficientFunds as exc:
        text, markup = funds_hint(
            balance=exc.balance,
            required=exc.required,
            last_bonus_at=user.last_bonus_at,
            daily_bonus=settings_service.daily_bonus,
            in_private=False,
        )
        await message.reply(text, reply_markup=markup)
        return

    game: TicTacToeGame | None = None
    try:
        game = tictactoe.create(
            chat_id=message.chat.id,
            player_x=user.id,
            player_x_name=user.first_name or str(user.id),
            stake=stake,
        )
        prompt = await message.reply(
            "❌⭕️ <b>Вызов на партию!</b>\n\n"
            f"{mention(game.player_x, game.player_x_name)} играет за ❌\n"
            f"Ставка: <b>{fmt_amount(stake)}</b> 🪙\n\n"
            "Кто примет вызов?",
            reply_markup=ttt_challenge_keyboard(game.id),
        )
    except Exception:
        logger.exception("Не удалось создать партию для %s", user.id)
        if game is not None:
            tictactoe.remove(game.id)
        with contextlib.suppress(Exception):
            await economy.change_balance(
                user.id,
                stake,
                kind="refund",
                description="Крестики-нолики: ставка возвращена",
            )
        await message.reply("⚠️ Не удалось создать партию — ставка возвращена.")
        return

    game.message_id = prompt.message_id


@router.callback_query(F.data.startswith("ttt:accept:"))
async def accept_game(
    callback: CallbackQuery,
    user: User,
    tictactoe: TicTacToeManager,
    economy: EconomyService,
    settings_service: SettingsService,
) -> None:
    game_id = (callback.data or "").split(":", 2)[2]
    game = tictactoe.get(game_id)
    if game is None:
        await callback.answer("⌛️ Партия недоступна", show_alert=True)
        return
    if game.player_x == user.id:
        await callback.answer("Нельзя принять собственный вызов", show_alert=True)
        return
    if game.player_o is not None:
        await callback.answer("Партия уже началась", show_alert=True)
        return

    if not settings_service.game_enabled(KEY_TICTACTOE):
        tictactoe.remove(game_id)
        with contextlib.suppress(Exception):
            await economy.change_balance(
                game.player_x,
                game.stake,
                kind="refund",
                description="Крестики-нолики: игра отключена",
            )
        if callback.message:
            with contextlib.suppress(Exception):
                await callback.message.edit_text(
                    "⛔️ Крестики-нолики отключены — ставка возвращена."
                )
        await callback.answer("Игра отключена", show_alert=True)
        return

    if user.balance < game.stake:
        await _answer_funds(callback, user, game.stake, settings_service)
        return

    try:
        await economy.change_balance(
            user.id,
            -game.stake,
            kind="bet",
            description=f"Крестики-нолики: ставка {game.stake}",
        )
    except InsufficientFunds as exc:
        await _answer_funds(callback, user, exc.required, settings_service)
        return

    # Пока шло списание, партию мог забрать janitor или её уже принял другой
    # игрок — тогда ставка второму участнику не нужна, возвращаем монеты.
    if tictactoe.get(game_id) is not game or game.player_o is not None:
        with contextlib.suppress(Exception):
            await economy.change_balance(
                user.id,
                game.stake,
                kind="refund",
                description="Крестики-нолики: ставка возвращена (партия занята)",
            )
        await callback.answer("⌛️ Партия уже недоступна", show_alert=True)
        return

    game.player_o = user.id
    game.player_o_name = user.first_name or str(user.id)
    game.turn = "X"
    game.touch()

    if callback.message:
        await callback.message.edit_text(
            _render_board_text(game, f"Ход: {mention(game.player_x, game.player_x_name)} ❌"),
            reply_markup=ttt_board_keyboard(game),
        )
        game.message_id = callback.message.message_id
    await callback.answer("Игра началась!")


@router.callback_query(F.data.startswith("ttt:move:"))
async def make_move(
    callback: CallbackQuery,
    user: User,
    db: Database,
    tictactoe: TicTacToeManager,
    economy: EconomyService,
) -> None:
    _, _, game_id, raw_index = (callback.data or "").split(":")
    game = tictactoe.get(game_id)
    if game is None:
        await callback.answer("⌛️ Партия завершена", show_alert=True)
        return
    if not game.is_ready:
        await callback.answer("Партия ещё не началась", show_alert=True)
        return
    if game.symbol_of(user.id) is None:
        await callback.answer("Вы не участник партии", show_alert=True)
        return
    if game.turn != game.symbol_of(user.id):
        await callback.answer("Сейчас не ваш ход", show_alert=True)
        return

    index = int(raw_index)
    if not game.make_move(index, user.id):
        await callback.answer("Клетка уже занята", show_alert=True)
        return

    winner_symbol = game.winner
    if winner_symbol is not None or game.is_draw:
        tictactoe.remove(game.id)
        await _finish_game(callback, game, db, economy, winner_symbol)
        return

    next_player = game.current_player
    next_name = game.player_x_name if game.turn == "X" else (game.player_o_name or "")
    status = f"Ход: {mention(next_player, next_name)} {_SYMBOL[game.turn]}"
    if callback.message:
        await callback.message.edit_text(
            _render_board_text(game, status), reply_markup=ttt_board_keyboard(game)
        )
    await callback.answer()


async def _finish_game(
    callback: CallbackQuery,
    game: TicTacToeGame,
    db: Database,
    economy: EconomyService,
    winner_symbol: str | None,
) -> None:
    pot = game.stake * 2
    if winner_symbol is None:
        for player_id in (game.player_x, game.player_o):
            if player_id:
                await economy.change_balance(
                    int(player_id),
                    game.stake,
                    kind="refund",
                    description="Крестики-нолики: ничья",
                )
                await increment_game_stats(db, int(player_id), won=False, draw=True)
        status = "🤝 <b>Ничья!</b> Ставки возвращены."
    else:
        winner_id = game.player_x if winner_symbol == "X" else int(game.player_o or 0)
        loser_id = int(game.player_o or 0) if winner_symbol == "X" else game.player_x
        winner_name = (
            game.player_x_name if winner_symbol == "X" else (game.player_o_name or "")
        )
        try:
            await economy.change_balance(
                winner_id, pot, kind="game_win", description="Крестики-нолики: победа"
            )
        except Exception:
            logger.exception("Не удалось выплатить выигрыш в партии %s", game.id)
            for player_id in (game.player_x, game.player_o):
                if player_id:
                    with contextlib.suppress(Exception):
                        await economy.change_balance(
                            int(player_id),
                            game.stake,
                            kind="refund",
                            description="Крестики-нолики: возврат (ошибка выплаты)",
                        )
            status = "⚠️ Не удалось выплатить выигрыш — ставки возвращены."
        else:
            await increment_game_stats(db, winner_id, won=True)
            await increment_game_stats(db, loser_id, won=False)
            status = (
                f"🏆 <b>Победитель:</b> {mention(winner_id, winner_name)} {_SYMBOL[winner_symbol]}\n"
                f"💰 Выигрыш: <b>+{fmt_amount(pot)}</b> 🪙"
            )

    if callback.message:
        await callback.message.edit_text(_render_board_text(game, status))
    await callback.answer("Партия завершена")


@router.callback_query(F.data.startswith("ttt:cancel:"))
async def cancel_game(
    callback: CallbackQuery,
    user: User,
    tictactoe: TicTacToeManager,
    economy: EconomyService,
) -> None:
    game_id = (callback.data or "").split(":", 2)[2]
    game = tictactoe.get(game_id)
    if game is None:
        await callback.answer("⌛️ Партия недоступна", show_alert=True)
        return
    if game.player_x != user.id:
        await callback.answer("Отменить может только автор вызова", show_alert=True)
        return

    tictactoe.remove(game.id)
    try:
        await economy.change_balance(
            game.player_x,
            game.stake,
            kind="refund",
            description="Крестики-нолики: отмена вызова",
        )
    except Exception:
        pass

    if callback.message:
        await callback.message.edit_text(
            f"❌ Вызов отменён. Возвращено <b>{fmt_amount(game.stake)}</b> 🪙"
        )
    await callback.answer("Отменено")
