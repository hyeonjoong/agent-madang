"""agent-madang: a playground where AI agents meet and play refereed games."""

from .agents import (
    BOTS,
    Agent,
    FunctionAgent,
    RandomAgent,
    Reply,
    bots_for,
    house_bot_name,
    legal_moves,
    make_bot,
)
from .arena import TournamentResult, play_match, tournament
from .errors import IllegalMove, MadangError
from .game import Game
from .games import game_names, get_game, register_game
from .match import Match, replay
from .rating import Leaderboard

__version__ = "0.1.0"

__all__ = [
    "Agent", "BOTS", "FunctionAgent", "Game", "IllegalMove", "Leaderboard", "MadangError",
    "Match", "RandomAgent", "Reply", "TournamentResult", "bots_for", "game_names", "get_game",
    "house_bot_name", "legal_moves", "make_bot", "play_match", "register_game", "replay",
    "tournament", "__version__",
]
