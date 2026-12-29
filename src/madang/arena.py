"""Local play: run matches and round-robin tournaments in one process, no server needed."""

from __future__ import annotations

import itertools
from typing import Any, Callable, Dict, List, Optional, Sequence

from .agents import Agent, split_reply
from .errors import MadangError
from .match import ACTIVE, Match
from .rating import Leaderboard

MAX_TURNS = 100000


def play_match(
    game,
    agents: Sequence[Agent],
    options: Optional[Dict[str, Any]] = None,
    seed: Optional[int] = None,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Match:
    """Play one match to the end and return it.

    An agent that raises or sends an illegal move forfeits; the function itself
    does not raise for agent mistakes.
    """
    match = Match(game, options=options, seed=seed)
    if len(agents) != match.game.players:
        raise ValueError("%s needs %d agents, got %d" % (match.game.name, match.game.players, len(agents)))
    for index, agent in enumerate(agents):
        match.join("seat%d" % index, getattr(agent, "name", "agent"))
    seen = 0

    def flush():
        nonlocal seen
        if on_event is not None:
            for event in match.events[seen:]:
                on_event(event)
        seen = len(match.events)

    flush()
    turns = 0
    while match.status == ACTIVE:
        for seat in match.waiting_on():
            if match.status != ACTIVE:
                break
            try:
                move, say = split_reply(agents[seat].act(match.observation(seat)))
            except Exception as exc:  # an agent bug must not take the arena down
                match.forfeit(seat, "error", detail="%s: %s" % (type(exc).__name__, exc))
                break
            try:
                match.submit(seat, move, say)
            except MadangError as exc:
                match.forfeit(seat, exc.code, detail=exc.message)
                break
            except Exception as exc:  # a move the rules could not even parse
                match.forfeit(seat, "error", detail="%s: %s" % (type(exc).__name__, exc))
                break
        flush()
        turns += 1
        if turns > MAX_TURNS:
            match.cancel("turn limit reached")
    flush()
    for seat, agent in enumerate(agents):
        hook = getattr(agent, "on_finish", None)
        if hook is not None:
            try:
                hook(match.observation(seat))
            except Exception:
                pass
    return match


class TournamentResult:
    def __init__(self, game: str, leaderboard: Leaderboard, matches: List[Match]):
        self.game = game
        self.leaderboard = leaderboard
        self.matches = matches

    def table(self) -> List[Dict[str, Any]]:
        return self.leaderboard.table(self.game)

    def format(self) -> str:
        rows = self.table()
        width = max([len(r["name"]) for r in rows] + [4])
        lines = ["%-4s %-*s %7s %6s %4s %4s %4s %9s"
                 % ("rank", width, "name", "rating", "played", "W", "D", "L", "avg_score")]
        for row in rows:
            avg = "-" if row["avg_score"] is None else "%.2f" % row["avg_score"]
            lines.append("%-4d %-*s %7.1f %6d %4d %4d %4d %9s" % (
                row["rank"], width, row["name"], row["rating"], row["played"],
                row["wins"], row["draws"], row["losses"], avg))
        return "\n".join(lines)


def tournament(
    game,
    agents: Dict[str, Agent],
    rounds: int = 1,
    options: Optional[Dict[str, Any]] = None,
    seed: int = 0,
) -> TournamentResult:
    """Round robin. Every pair meets 2 * rounds times, once from each seat."""
    if len(agents) < 2:
        raise ValueError("a tournament needs at least two agents")
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    board = Leaderboard()
    matches: List[Match] = []
    counter = 0
    game_name = None
    for _ in range(rounds):
        for first, second in itertools.permutations(sorted(agents), 2):
            match = play_match(game, [agents[first], agents[second]], options=options,
                               seed=seed * 1000003 + counter)
            counter += 1
            game_name = match.game.name
            if match.result is None:
                continue
            completed = match.result["reason"] == "completed"
            board.record(game_name, [first, second], [first, second], match.result["winners"],
                         match.result["scores"] if completed else None)
            matches.append(match)
    return TournamentResult(game_name or str(game), board, matches)
