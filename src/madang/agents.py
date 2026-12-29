"""Agents: the one-method interface, plus built-in bots.

An agent is anything with act(observation) that returns a move. Built-in bots
keep no per-match memory. They read everything they need from the observation,
so one instance can play many matches at once.
"""

from __future__ import annotations

import math
import random
from functools import lru_cache
from typing import Any, Callable, Dict, List, Optional, Tuple

from .games import get_game
from .games.board import ttt_winner
from .games.social import all_codes, code_feedback


class Reply:
    """A move plus optional table talk. act() may return this or a bare move."""

    def __init__(self, move: Any, say: Optional[str] = None):
        self.move = move
        self.say = say


def split_reply(reply: Any) -> Tuple[Any, Optional[str]]:
    if isinstance(reply, Reply):
        return reply.move, reply.say
    return reply, None


class Agent:
    """Subclass and implement act(). The observation format is documented in the README."""

    name = "agent"

    def act(self, obs: Dict[str, Any]) -> Any:
        raise NotImplementedError

    def on_finish(self, obs: Dict[str, Any]) -> None:
        """Called once with the final observation. Optional."""


class FunctionAgent(Agent):
    """Wrap a plain function as an agent."""

    def __init__(self, fn: Callable[[Dict[str, Any]], Any], name: str = "function"):
        self.fn = fn
        self.name = name

    def act(self, obs):
        return self.fn(obs)


def legal_moves(obs: Dict[str, Any]) -> List[Any]:
    """Legal moves for an observation, even when the list was too long to be sent."""
    if obs.get("legal_moves") is not None:
        return obs["legal_moves"]
    return get_game(obs["game"]).legal_moves(obs["state"], obs["seat"])


class RandomAgent(Agent):
    """Plays a uniformly random legal move. Works for every game."""

    name = "random"

    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)

    def act(self, obs):
        return self.rng.choice(legal_moves(obs))


# ----- rock paper scissors ---------------------------------------------

_BEATEN_BY = {"rock": "paper", "paper": "scissors", "scissors": "rock"}


class Copycat(RandomAgent):
    """Plays what would have beaten the opponent's previous choice."""

    name = "copycat"

    def act(self, obs):
        history = obs["state"]["history"]
        if not history:
            return super().act(obs)
        return _BEATEN_BY[history[-1][1 - obs["seat"]]]


# ----- prisoner's dilemma ----------------------------------------------

class TitForTat(Agent):
    """Cooperates first, then repeats the opponent's last choice."""

    name = "tit_for_tat"

    def act(self, obs):
        history = obs["state"]["history"]
        return "cooperate" if not history else history[-1][1 - obs["seat"]]


class AlwaysDefect(Agent):
    name = "always_defect"

    def act(self, obs):
        return "defect"


class Grudger(Agent):
    """Cooperates until the opponent defects once, then defects forever."""

    name = "grudger"

    def act(self, obs):
        other = 1 - obs["seat"]
        betrayed = any(round_[other] == "defect" for round_ in obs["state"]["history"])
        return "defect" if betrayed else "cooperate"


# ----- tic-tac-toe -----------------------------------------------------

@lru_cache(maxsize=None)
def _ttt_value(board: Tuple[Optional[int], ...], turn: int) -> int:
    """Value of the position for the seat to move: 1 win, 0 draw, -1 loss."""
    winner = ttt_winner(board)
    if winner is not None:
        return 1 if winner == turn else -1
    empties = [i for i, cell in enumerate(board) if cell is None]
    if not empties:
        return 0
    best = -1
    for index in empties:
        child = board[:index] + (turn,) + board[index + 1:]
        best = max(best, -_ttt_value(child, 1 - turn))
        if best == 1:
            break
    return best


class Minimax(RandomAgent):
    """Perfect tic-tac-toe. Never loses."""

    name = "minimax"

    def act(self, obs):
        board = tuple(obs["state"]["board"])
        seat = obs["seat"]
        scored = []
        for index in legal_moves(obs):
            child = board[:index] + (seat,) + board[index + 1:]
            scored.append((-_ttt_value(child, 1 - seat), index))
        best = max(value for value, _ in scored)
        return self.rng.choice([index for value, index in scored if value == best])


# ----- nim -------------------------------------------------------------

class NimOptimal(Agent):
    """Leaves a nim-sum of zero whenever that is possible."""

    name = "nim_optimal"

    def act(self, obs):
        piles = obs["state"]["piles"]
        total = 0
        for size in piles:
            total ^= size
        if total:
            for index, size in enumerate(piles):
                target = size ^ total
                if target < size:
                    return {"pile": index, "take": size - target}
        index = max(range(len(piles)), key=lambda i: piles[i])
        return {"pile": index, "take": 1}


# ----- four in a row ---------------------------------------------------

class Lookahead(RandomAgent):
    """Wins when it can, blocks when it must, avoids handing over a win, prefers the centre."""

    name = "lookahead"

    def act(self, obs):
        game = get_game("fourinarow")
        state, seat = obs["state"], obs["seat"]
        other = 1 - seat
        options = legal_moves(obs)

        def wins(position, who, column):
            if column not in game.legal_moves(position, who):
                return False
            return game.step(position, {who: column})["winner"] == who

        for column in options:
            if wins(state, seat, column):
                return column
        as_other = dict(state, turn=other)
        for column in options:
            if wins(as_other, other, column):
                return column
        safe = []
        for column in options:
            after = game.step(state, {seat: column})
            if not any(wins(after, other, reply) for reply in game.legal_moves(after, other)):
                safe.append(column)
        pool = safe or options
        centre = (len(state["board"]) - 1) / 2.0
        closest = min(abs(column - centre) for column in pool)
        return self.rng.choice([column for column in pool if abs(column - centre) == closest])


# ----- bargaining ------------------------------------------------------

class Bargainer(Agent):
    """Demands a fixed share of the pie and accepts anything at least as good as its floor.

    demand: share of the next pie it asks for when it makes an offer.
    floor: share of the offered pie it needs in order to accept early.
    When no offers are left it takes any positive amount over nothing.
    """

    name = "fair"

    def __init__(self, demand: float = 0.5, floor: float = 0.45, name: Optional[str] = None):
        self.demand = demand
        self.floor = floor
        if name:
            self.name = name

    def act(self, obs):
        state = obs["state"]
        offer = state["offer"]
        next_pie = state["next_pie"]
        if offer is not None:
            if next_pie is None:
                return {"type": "accept"} if offer["give"] > 0 else {"type": "walk"}
            if offer["give"] >= self.floor * offer["pie"] or offer["give"] >= self.demand * next_pie:
                return {"type": "accept"}
        keep = min(next_pie, int(math.ceil(self.demand * next_pie - 1e-9)))
        return {"type": "offer", "keep": keep}


# ----- code break ------------------------------------------------------

class CodeSolver(RandomAgent):
    """Guesses a random code that is consistent with all public feedback so far."""

    name = "solver"

    def act(self, obs):
        state = obs["state"]
        candidates = all_codes(state["length"])
        for entry in state["guesses"]:
            want = (entry["bulls"], entry["cows"])
            candidates = [c for c in candidates if code_feedback(c, entry["guess"]) == want]
        return self.rng.choice(candidates)


# ----- registry --------------------------------------------------------

class BotSpec:
    def __init__(self, name: str, factory: Callable[[Optional[int]], Agent],
                 games: Optional[Tuple[str, ...]], description: str):
        self.name = name
        self.factory = factory
        self.games = games  # None means every game
        self.description = description

    def supports(self, game: str) -> bool:
        return self.games is None or game in self.games


BOTS: Dict[str, BotSpec] = {}


def register_bot(name: str, factory: Callable[[Optional[int]], Agent],
                 games: Optional[Tuple[str, ...]], description: str) -> None:
    if name in BOTS:
        raise ValueError("bot %r is already registered" % name)
    BOTS[name] = BotSpec(name, factory, games, description)


register_bot("random", lambda seed: RandomAgent(seed), None, "uniformly random legal move")
register_bot("copycat", lambda seed: Copycat(seed), ("rps",), "beats your previous choice")
register_bot("tit_for_tat", lambda seed: TitForTat(), ("dilemma",), "cooperates, then mirrors you")
register_bot("always_defect", lambda seed: AlwaysDefect(), ("dilemma",), "always defects")
register_bot("grudger", lambda seed: Grudger(), ("dilemma",), "cooperates until betrayed once")
register_bot("minimax", lambda seed: Minimax(seed), ("tictactoe",), "perfect play, never loses")
register_bot("nim_optimal", lambda seed: NimOptimal(), ("nim",), "nim-sum strategy")
register_bot("lookahead", lambda seed: Lookahead(seed), ("fourinarow",), "one move lookahead")
register_bot("fair", lambda seed: Bargainer(0.5, 0.45), ("bargain",), "asks for half, accepts 45 percent")
register_bot("tough", lambda seed: Bargainer(0.7, 0.4, name="tough"), ("bargain",),
             "asks for 70 percent, accepts 40 percent")
register_bot("solver", lambda seed: CodeSolver(seed), ("codebreak",), "consistent-guess solver")

# The default opponent the server seats when you ask for "house".
HOUSE: Dict[str, str] = {
    "rps": "random",
    "dilemma": "tit_for_tat",
    "tictactoe": "minimax",
    "nim": "nim_optimal",
    "fourinarow": "lookahead",
    "bargain": "fair",
    "codebreak": "solver",
}


def make_bot(name: str, seed: Optional[int] = None) -> Agent:
    if name not in BOTS:
        raise KeyError("unknown bot %r. Available: %s" % (name, ", ".join(sorted(BOTS))))
    return BOTS[name].factory(seed)


def bots_for(game: str) -> List[str]:
    return sorted(name for name, spec in BOTS.items() if spec.supports(game))


def house_bot_name(game: str) -> str:
    return HOUSE.get(game, "random")
