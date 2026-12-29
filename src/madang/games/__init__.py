"""Game registry."""

from __future__ import annotations

from typing import Dict, List

from ..errors import UnknownGame
from ..game import Game
from .board import FourInARow, Nim, TicTacToe
from .simultaneous import PrisonersDilemma, RockPaperScissors
from .social import Bargain, CodeBreak

_REGISTRY: Dict[str, Game] = {}


def register_game(game: Game) -> Game:
    """Add a game instance to the registry. Names must be unique."""
    if not game.name or not game.name.replace("_", "").isalnum():
        raise ValueError("game name must be alphanumeric: %r" % (game.name,))
    if game.name in _REGISTRY:
        raise ValueError("game %r is already registered" % game.name)
    _REGISTRY[game.name] = game
    return game


def get_game(name) -> Game:
    if isinstance(name, Game):
        return name
    if not isinstance(name, str) or name not in _REGISTRY:
        raise UnknownGame("unknown game %r" % (name,), available=sorted(_REGISTRY))
    return _REGISTRY[name]


def game_names() -> List[str]:
    return sorted(_REGISTRY)


for _game in (
    RockPaperScissors(),
    PrisonersDilemma(),
    TicTacToe(),
    Nim(),
    FourInARow(),
    Bargain(),
    CodeBreak(),
):
    register_game(_game)
