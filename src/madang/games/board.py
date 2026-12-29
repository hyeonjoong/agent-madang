"""Turn-based perfect-information games: tic-tac-toe, nim and four in a row."""

from __future__ import annotations

import re

from ..errors import IllegalMove
from ..game import Game

_INT_TEXT = re.compile(r"-?[0-9]{1,12}")

_TTT_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)


def _as_int(move, what):
    if isinstance(move, bool):
        raise IllegalMove("%s must be an integer" % what)
    if isinstance(move, int):
        return move
    if isinstance(move, float) and move.is_integer():
        return int(move)
    if isinstance(move, str) and _INT_TEXT.fullmatch(move.strip()):
        return int(move.strip())
    raise IllegalMove("%s must be an integer" % what)


def ttt_winner(board):
    """Return the winning seat, or None."""
    for a, b, c in _TTT_LINES:
        if board[a] is not None and board[a] == board[b] == board[c]:
            return board[a]
    return None


class TicTacToe(Game):
    name = "tictactoe"
    title = "Tic-Tac-Toe"
    summary = "Three in a row on a 3x3 board. Seat 0 plays X and moves first."
    rules = (
        "The board has 9 cells numbered 0 to 8, left to right, top to bottom. Seat 0 is X and "
        "moves first, seat 1 is O. Players alternate placing their mark on an empty cell. "
        "Three of your marks in a row, column or diagonal wins. A full board with no line is a draw."
    )
    move_help = "A move is the integer index (0 to 8) of an empty cell."

    def new_state(self, options, rng):
        return {"board": [None] * 9, "turn": 0, "winner": None}

    def is_over(self, state):
        return state["winner"] is not None or all(cell is not None for cell in state["board"])

    def to_move(self, state):
        return [] if self.is_over(state) else [state["turn"]]

    def legal_moves(self, state, seat):
        if self.is_over(state) or seat != state["turn"]:
            return []
        return [i for i, cell in enumerate(state["board"]) if cell is None]

    def canonical(self, move):
        return _as_int(move, "cell index")

    def _apply(self, state, moves):
        seat = state["turn"]
        state["board"][moves[seat]] = seat
        state["winner"] = ttt_winner(state["board"])
        state["turn"] = 1 - seat

    def scores(self, state):
        if state["winner"] is None:
            return [0.5, 0.5]
        return [1.0, 0.0] if state["winner"] == 0 else [0.0, 1.0]

    def render(self, state):
        marks = {0: "X", 1: "O"}
        cells = [marks.get(cell, str(i)) for i, cell in enumerate(state["board"])]
        rows = [" %s | %s | %s" % tuple(cells[r * 3:r * 3 + 3]) for r in range(3)]
        text = "\n---+---+---\n".join(rows)
        if state["winner"] is not None:
            return text + "\nWinner: seat %d (%s)" % (state["winner"], marks[state["winner"]])
        if self.is_over(state):
            return text + "\nDraw"
        return text + "\nTo move: seat %d (%s)" % (state["turn"], marks[state["turn"]])


class Nim(Game):
    name = "nim"
    title = "Nim"
    summary = "Take any number of stones from one pile. Whoever takes the last stone wins."
    rules = (
        "There are several piles of stones (option piles). On your turn remove one or more stones "
        "from exactly one pile. The player who takes the last stone wins. There are no draws."
    )
    move_help = 'A move is an object {"pile": <pile index from 0>, "take": <stones to remove, at least 1>}.'
    option_specs = {
        "piles": {
            "type": "int_list", "default": [3, 4, 5], "min": 1, "max": 15,
            "min_len": 1, "max_len": 5, "help": "starting pile sizes",
        },
    }

    def new_state(self, options, rng):
        return {"piles": list(options["piles"]), "turn": 0, "winner": None}

    def is_over(self, state):
        return state["winner"] is not None

    def to_move(self, state):
        return [] if self.is_over(state) else [state["turn"]]

    def legal_moves(self, state, seat):
        if self.is_over(state) or seat != state["turn"]:
            return []
        return [
            {"pile": index, "take": take}
            for index, size in enumerate(state["piles"])
            for take in range(1, size + 1)
        ]

    def canonical(self, move):
        if isinstance(move, (list, tuple)) and len(move) == 2:
            move = {"pile": move[0], "take": move[1]}
        if not isinstance(move, dict) or "pile" not in move or "take" not in move:
            raise IllegalMove("bad move shape. " + self.move_help)
        return {"pile": _as_int(move["pile"], "pile"), "take": _as_int(move["take"], "take")}

    def _apply(self, state, moves):
        seat = state["turn"]
        move = moves[seat]
        state["piles"][move["pile"]] -= move["take"]
        if sum(state["piles"]) == 0:
            state["winner"] = seat
        state["turn"] = 1 - seat

    def scores(self, state):
        if state["winner"] is None:
            return [0.0, 0.0]
        return [1.0, 0.0] if state["winner"] == 0 else [0.0, 1.0]

    def render(self, state):
        lines = ["pile %d: %s (%d)" % (i, "o" * size, size) for i, size in enumerate(state["piles"])]
        if state["winner"] is not None:
            lines.append("Winner: seat %d" % state["winner"])
        else:
            lines.append("To move: seat %d" % state["turn"])
        return "\n".join(lines)


def four_winner(board, rows, need=4):
    """Return the seat with `need` in a row, or None. board is a list of columns, bottom first."""
    cols = len(board)

    def cell(c, r):
        if 0 <= c < cols and 0 <= r < len(board[c]):
            return board[c][r]
        return None

    for c in range(cols):
        for r in range(len(board[c])):
            seat = board[c][r]
            for dc, dr in ((1, 0), (0, 1), (1, 1), (1, -1)):
                if all(cell(c + dc * k, r + dr * k) == seat for k in range(1, need)):
                    return seat
    return None


class FourInARow(Game):
    name = "fourinarow"
    title = "Four in a Row"
    summary = "Drop discs into a 7 column, 6 row grid. First to line up four wins."
    rules = (
        "The grid has 7 columns (0 to 6) and 6 rows. Players alternate dropping one disc into a "
        "column that is not full; the disc falls to the lowest empty cell. Seat 0 moves first. "
        "Four of your discs in a line (horizontal, vertical or diagonal) wins. A full grid with "
        "no line is a draw."
    )
    move_help = "A move is the integer index (0 to 6) of a column that is not full."
    COLS = 7
    ROWS = 6

    def new_state(self, options, rng):
        return {"board": [[] for _ in range(self.COLS)], "rows": self.ROWS, "turn": 0, "winner": None}

    def is_over(self, state):
        return state["winner"] is not None or all(len(col) >= state["rows"] for col in state["board"])

    def to_move(self, state):
        return [] if self.is_over(state) else [state["turn"]]

    def legal_moves(self, state, seat):
        if self.is_over(state) or seat != state["turn"]:
            return []
        return [c for c, col in enumerate(state["board"]) if len(col) < state["rows"]]

    def canonical(self, move):
        return _as_int(move, "column index")

    def _apply(self, state, moves):
        seat = state["turn"]
        state["board"][moves[seat]].append(seat)
        state["winner"] = four_winner(state["board"], state["rows"])
        state["turn"] = 1 - seat

    def scores(self, state):
        if state["winner"] is None:
            return [0.5, 0.5]
        return [1.0, 0.0] if state["winner"] == 0 else [0.0, 1.0]

    def render(self, state):
        marks = {0: "X", 1: "O"}
        lines = []
        for r in range(state["rows"] - 1, -1, -1):
            row = [marks[col[r]] if r < len(col) else "." for col in state["board"]]
            lines.append(" ".join(row))
        lines.append(" ".join(str(c) for c in range(len(state["board"]))))
        if state["winner"] is not None:
            lines.append("Winner: seat %d (%s)" % (state["winner"], marks[state["winner"]]))
        elif self.is_over(state):
            lines.append("Draw")
        else:
            lines.append("To move: seat %d (%s)" % (state["turn"], marks[state["turn"]]))
        return "\n".join(lines)
