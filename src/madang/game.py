"""The Game contract.

A game is a pure rule book. It never stores anything itself: every method takes
a state (a JSON-serializable dict) and returns data. The Match class in
match.py is the referee that owns the state, the clock and the event log.

Rules for implementers:

- State must be JSON-serializable (dict, list, str, int, float, bool, None).
- legal_moves() must depend only on information the acting seat can see, so it
  also works on the output of observe().
- observe(state, seat) must remove anything that seat is not allowed to know.
  observe(state, None) is the spectator view.
- step() must not mutate its input. The base class deep-copies for you; only
  implement _apply().
"""

from __future__ import annotations

import copy
import random
from typing import Any, Dict, List, Optional

from .errors import IllegalMove, InvalidOptions


def _same(a: Any, b: Any) -> bool:
    """Equality that also requires the same types all the way down."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _short(value: Any, limit: int = 80) -> str:
    """repr() for error messages: escaped and bounded, whatever the client sent."""
    try:
        text = repr(value)
    except Exception:
        text = "<unprintable>"
    return text if len(text) <= limit else text[:limit] + "..."


class Game:
    name: str = ""
    title: str = ""
    summary: str = ""
    rules: str = ""
    move_help: str = ""
    players: int = 2
    simultaneous: bool = False

    # option name -> {"type": "int" | "float" | "int_list", "default": ...,
    #                 "min": ..., "max": ..., "min_len": ..., "max_len": ..., "help": ...}
    option_specs: Dict[str, Dict[str, Any]] = {}

    # ----- options -----------------------------------------------------

    def resolve_options(self, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Merge user options with defaults and validate them."""
        if options is None:
            options = {}
        if not isinstance(options, dict):
            raise InvalidOptions("options must be an object")
        unknown = sorted(set(options) - set(self.option_specs))
        if unknown:
            raise InvalidOptions(
                "unknown option(s) for %s: %s" % (self.name, ", ".join(repr(k) for k in unknown)),
                allowed=sorted(self.option_specs),
            )
        resolved: Dict[str, Any] = {}
        for key, spec in self.option_specs.items():
            value = options.get(key, spec["default"])
            resolved[key] = self._check_option(key, spec, value)
        return resolved

    @staticmethod
    def _check_number(key: str, spec: Dict[str, Any], value: Any, kind: str) -> Any:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidOptions("option %s must be a number" % key)
        if kind == "int":
            if isinstance(value, float) and not value.is_integer():
                raise InvalidOptions("option %s must be an integer" % key)
            value = int(value)
        else:
            try:
                value = float(value)
            except OverflowError:
                raise InvalidOptions("option %s is out of range" % key)
            if value != value or value in (float("inf"), float("-inf")):
                raise InvalidOptions("option %s must be finite" % key)
        low, high = spec.get("min"), spec.get("max")
        if low is not None and value < low:
            raise InvalidOptions("option %s must be >= %s" % (key, low))
        if high is not None and value > high:
            raise InvalidOptions("option %s must be <= %s" % (key, high))
        return value

    def _check_option(self, key: str, spec: Dict[str, Any], value: Any) -> Any:
        kind = spec["type"]
        if kind in ("int", "float"):
            return self._check_number(key, spec, value, kind)
        if kind == "int_list":
            if not isinstance(value, (list, tuple)):
                raise InvalidOptions("option %s must be a list of integers" % key)
            min_len, max_len = spec.get("min_len", 1), spec.get("max_len", 64)
            if not (min_len <= len(value) <= max_len):
                raise InvalidOptions(
                    "option %s must have between %d and %d items" % (key, min_len, max_len)
                )
            return [self._check_number(key, spec, item, "int") for item in value]
        raise InvalidOptions("option %s has an unsupported type" % key)

    # ----- rule book (override these) ----------------------------------

    def new_state(self, options: Dict[str, Any], rng: random.Random) -> Dict[str, Any]:
        raise NotImplementedError

    def is_over(self, state: Dict[str, Any]) -> bool:
        raise NotImplementedError

    def to_move(self, state: Dict[str, Any]) -> List[int]:
        """Seats that must act now. Empty when the game is over."""
        raise NotImplementedError

    def legal_moves(self, state: Dict[str, Any], seat: int) -> List[Any]:
        """Every legal move for this seat, in canonical form."""
        raise NotImplementedError

    def canonical(self, move: Any) -> Any:
        """Coerce loosely formatted input to canonical form, or raise IllegalMove."""
        return move

    def _apply(self, state: Dict[str, Any], moves: Dict[int, Any]) -> None:
        """Mutate state in place. Only called with validated, canonical moves."""
        raise NotImplementedError

    def scores(self, state: Dict[str, Any]) -> List[float]:
        raise NotImplementedError

    def observe(self, state: Dict[str, Any], seat: Optional[int]) -> Dict[str, Any]:
        """What a seat (or a spectator when seat is None) may see."""
        return copy.deepcopy(state)

    def render(self, state: Dict[str, Any]) -> str:
        """Plain text picture of an observed state, for humans and LLM agents."""
        return ""

    # ----- provided ----------------------------------------------------

    def normalize(self, state: Dict[str, Any], seat: int, move: Any) -> Any:
        """Return the canonical form of a legal move, or raise IllegalMove."""
        if seat not in self.to_move(state):
            raise IllegalMove("seat %s has no move to make right now" % seat)
        canon = self.canonical(move)
        legal = self.legal_moves(state, seat)
        for item in legal:
            # Strict match, so True or 1.0 never stand in for the integer 1.
            if _same(item, canon):
                return item
        raise IllegalMove(
            "move %s is not legal here. %s" % (_short(move), self.move_help),
            legal_moves=legal if len(legal) <= 32 else None,
        )

    def step(self, state: Dict[str, Any], moves: Dict[int, Any]) -> Dict[str, Any]:
        """Apply one full turn and return the new state. Input is not mutated."""
        expected = sorted(self.to_move(state))
        if sorted(moves) != expected:
            raise IllegalMove(
                "a turn needs exactly one move from seats %s, got %s" % (expected, sorted(moves))
            )
        canon = {seat: self.normalize(state, seat, move) for seat, move in moves.items()}
        new_state = copy.deepcopy(state)
        self._apply(new_state, canon)
        return new_state

    def info(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "summary": self.summary,
            "rules": self.rules,
            "move_help": self.move_help,
            "players": self.players,
            "simultaneous": self.simultaneous,
            "options": {
                key: {k: v for k, v in spec.items()} for key, spec in self.option_specs.items()
            },
        }
