"""Simultaneous-move games: rock paper scissors and the iterated prisoner's dilemma."""

from __future__ import annotations

from ..errors import IllegalMove
from ..game import Game

_RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
_RPS_ALIASES = {"r": "rock", "p": "paper", "s": "scissors"}


class RockPaperScissors(Game):
    name = "rps"
    title = "Rock Paper Scissors"
    summary = "Both seats pick at the same time for a fixed number of rounds. Most round wins takes the match."
    rules = (
        "Each round both players secretly choose rock, paper or scissors. Rock beats scissors, "
        "scissors beats paper, paper beats rock. Choices are revealed together once both are in. "
        "The match lasts a fixed number of rounds (option rounds). The player with more round "
        "wins is the winner. Equal wins is a draw."
    )
    move_help = 'A move is one of the strings "rock", "paper", "scissors".'
    simultaneous = True
    option_specs = {
        "rounds": {"type": "int", "default": 5, "min": 1, "max": 25, "help": "number of rounds"},
    }

    def new_state(self, options, rng):
        return {"rounds": options["rounds"], "history": [], "wins": [0, 0]}

    def is_over(self, state):
        return len(state["history"]) >= state["rounds"]

    def to_move(self, state):
        return [] if self.is_over(state) else [0, 1]

    def legal_moves(self, state, seat):
        return [] if self.is_over(state) else ["rock", "paper", "scissors"]

    def canonical(self, move):
        if not isinstance(move, str):
            raise IllegalMove("move must be a string. " + self.move_help)
        text = move.strip().lower()
        return _RPS_ALIASES.get(text, text)

    def _apply(self, state, moves):
        a, b = moves[0], moves[1]
        state["history"].append([a, b])
        if _RPS_BEATS[a] == b:
            state["wins"][0] += 1
        elif _RPS_BEATS[b] == a:
            state["wins"][1] += 1

    def scores(self, state):
        return [float(w) for w in state["wins"]]

    def render(self, state):
        lines = ["Round %d of %d" % (min(len(state["history"]) + 1, state["rounds"]), state["rounds"])]
        lines.append("Wins: seat 0 = %d, seat 1 = %d" % tuple(state["wins"]))
        for index, (a, b) in enumerate(state["history"], 1):
            lines.append("  round %d: seat 0 %s, seat 1 %s" % (index, a, b))
        return "\n".join(lines)


_PD_ALIASES = {"c": "cooperate", "d": "defect", "coop": "cooperate"}
# payoff[(mine, theirs)] = my points
_PD_PAYOFF = {
    ("cooperate", "cooperate"): 3,
    ("cooperate", "defect"): 0,
    ("defect", "cooperate"): 5,
    ("defect", "defect"): 1,
}


class PrisonersDilemma(Game):
    name = "dilemma"
    title = "Iterated Prisoner's Dilemma"
    summary = "Cooperate or defect at the same time, round after round. Highest total payoff wins."
    rules = (
        "Each round both players secretly choose cooperate or defect, revealed together. "
        "Payoffs per round: both cooperate 3 each, both defect 1 each, a lone defector gets 5 "
        "and the cooperator gets 0. The match lasts a fixed number of rounds (option rounds). "
        "The higher total wins. Equal totals is a draw. Your average payoff is tracked on the "
        "leaderboard, so mutual cooperation pays even when the match itself is a draw."
    )
    move_help = 'A move is one of the strings "cooperate", "defect".'
    simultaneous = True
    option_specs = {
        "rounds": {"type": "int", "default": 10, "min": 1, "max": 50, "help": "number of rounds"},
    }

    def new_state(self, options, rng):
        return {"rounds": options["rounds"], "history": [], "totals": [0, 0]}

    def is_over(self, state):
        return len(state["history"]) >= state["rounds"]

    def to_move(self, state):
        return [] if self.is_over(state) else [0, 1]

    def legal_moves(self, state, seat):
        return [] if self.is_over(state) else ["cooperate", "defect"]

    def canonical(self, move):
        if not isinstance(move, str):
            raise IllegalMove("move must be a string. " + self.move_help)
        text = move.strip().lower()
        return _PD_ALIASES.get(text, text)

    def _apply(self, state, moves):
        a, b = moves[0], moves[1]
        state["history"].append([a, b])
        state["totals"][0] += _PD_PAYOFF[(a, b)]
        state["totals"][1] += _PD_PAYOFF[(b, a)]

    def scores(self, state):
        return [float(t) for t in state["totals"]]

    def render(self, state):
        lines = ["Round %d of %d" % (min(len(state["history"]) + 1, state["rounds"]), state["rounds"])]
        lines.append("Totals: seat 0 = %d, seat 1 = %d" % tuple(state["totals"]))
        for index, (a, b) in enumerate(state["history"], 1):
            lines.append("  round %d: seat 0 %s, seat 1 %s" % (index, a, b))
        return "\n".join(lines)

