"""Крестики-нолики 1v1 с денежной ставкой."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field

WINNING_LINES: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)

EMPTY = "·"


@dataclass(slots=True)
class TicTacToeGame:
    id: str
    chat_id: int
    player_x: int
    player_x_name: str
    stake: int
    player_o: int | None = None
    player_o_name: str | None = None
    board: list[str] = field(default_factory=lambda: [EMPTY] * 9)
    turn: str = "X"
    message_id: int | None = None
    created_at: float = field(default_factory=time.monotonic)
    # Время последнего хода/принятия вызова. Таймаут janitor считает от него,
    # а не от создания: иначе партия, начатая через 14 минут после вызова,
    # закрывалась бы через минуту, а не через 15.
    last_activity: float = field(default_factory=time.monotonic)

    @property
    def is_ready(self) -> bool:
        return self.player_o is not None

    @property
    def current_player(self) -> int:
        return self.player_x if self.turn == "X" else int(self.player_o or 0)

    def symbol_of(self, user_id: int) -> str | None:
        if user_id == self.player_x:
            return "X"
        if user_id == self.player_o:
            return "O"
        return None

    def touch(self) -> None:
        """Отмечает активность партии (ход, принятие вызова)."""
        self.last_activity = time.monotonic()

    def make_move(self, index: int, user_id: int) -> bool:
        """Ставит символ игрока. False — ход невозможен."""
        symbol = self.symbol_of(user_id)
        if symbol is None or symbol != self.turn or not 0 <= index < 9:
            return False
        if self.board[index] != EMPTY:
            return False
        self.board[index] = symbol
        self.turn = "O" if symbol == "X" else "X"
        self.touch()
        return True

    @property
    def winner(self) -> str | None:
        for a, b, c in WINNING_LINES:
            if self.board[a] != EMPTY and self.board[a] == self.board[b] == self.board[c]:
                return self.board[a]
        return None

    @property
    def is_draw(self) -> bool:
        return self.winner is None and all(cell != EMPTY for cell in self.board)


class TicTacToeManager:
    def __init__(self) -> None:
        self._games: dict[str, TicTacToeGame] = {}

    def create(
        self, *, chat_id: int, player_x: int, player_x_name: str, stake: int
    ) -> TicTacToeGame:
        game = TicTacToeGame(
            id=secrets.token_hex(3),
            chat_id=chat_id,
            player_x=player_x,
            player_x_name=player_x_name,
            stake=stake,
        )
        self._games[game.id] = game
        return game

    def get(self, game_id: str) -> TicTacToeGame | None:
        return self._games.get(game_id)

    def remove(self, game_id: str) -> TicTacToeGame | None:
        return self._games.pop(game_id, None)

    def cleanup(self, ttl_seconds: float) -> list[TicTacToeGame]:
        now = time.monotonic()
        stale = [
            game
            for game in self._games.values()
            if now - game.last_activity > ttl_seconds
        ]
        for game in stale:
            self._games.pop(game.id, None)
        return stale
