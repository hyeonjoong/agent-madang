"""Games about dealing with another mind: bargaining and code breaking."""

from __future__ import annotations

import copy
import itertools

from ..errors import IllegalMove
from ..game import Game, _short
from .board import _as_int


def pie_at(state, offers_made):
    """Size of the pie for the offer made after `offers_made` earlier offers."""
    return max(1, int(round(state["pie"] * (state["discount"] ** offers_made))))


class Bargain(Game):
    name = "bargain"
    title = "Shrinking Pie Bargaining"
    summary = "Alternate offers to split a pie that shrinks with every rejection. No deal means nothing for both."
    rules = (
        "Two players split a pie of points (option pie). Seat 0 makes the first offer by saying "
        "how much of the pie it keeps; the rest goes to the other player. The other player either "
        "accepts, which ends the game with that split, or makes a counter offer. Every new offer "
        "is made on a smaller pie: the pie is multiplied by option discount after each offer. "
        "At most option max_offers offers can be made in total. When no offers are left, the "
        "player facing the last offer must accept it or walk away, and walking away gives both "
        "players 0. Your score is the points you end up with. The higher score wins the match, "
        "and average score is tracked on the leaderboard."
    )
    move_help = (
        'A move is {"type": "offer", "keep": <integer points you keep from the current pie>}, '
        '{"type": "accept"} or {"type": "walk"}.'
    )
    option_specs = {
        "pie": {"type": "int", "default": 100, "min": 2, "max": 1000, "help": "starting pie"},
        "max_offers": {"type": "int", "default": 6, "min": 1, "max": 20, "help": "total offers allowed"},
        "discount": {
            "type": "float", "default": 0.9, "min": 0.1, "max": 1.0,
            "help": "pie multiplier applied after each offer",
        },
    }

    def new_state(self, options, rng):
        state = {
            "pie": options["pie"],
            "max_offers": options["max_offers"],
            "discount": options["discount"],
            "offers_made": 0,
            "offer": None,
            "turn": 0,
            "done": False,
            "outcome": None,
            "shares": [0, 0],
            "history": [],
        }
        self._refresh(state)
        return state

    @staticmethod
    def _refresh(state):
        """Derived fields that make the observation easy to read."""
        can_offer = not state["done"] and state["offers_made"] < state["max_offers"]
        state["next_pie"] = pie_at(state, state["offers_made"]) if can_offer else None
        state["offers_left"] = state["max_offers"] - state["offers_made"]

    def is_over(self, state):
        return state["done"]

    def to_move(self, state):
        return [] if state["done"] else [state["turn"]]

    def legal_moves(self, state, seat):
        if state["done"] or seat != state["turn"]:
            return []
        moves = []
        if state["offer"] is not None:
            moves.append({"type": "accept"})
        if state["offers_made"] < state["max_offers"]:
            pie = pie_at(state, state["offers_made"])
            moves.extend({"type": "offer", "keep": keep} for keep in range(pie + 1))
        elif state["offer"] is not None:
            moves.append({"type": "walk"})
        return moves

    def canonical(self, move):
        if isinstance(move, str):
            move = {"type": move}
        if not isinstance(move, dict) or not isinstance(move.get("type"), str):
            raise IllegalMove("bad move shape. " + self.move_help)
        kind = move["type"].strip().lower()
        if kind == "offer":
            if "keep" not in move:
                raise IllegalMove('an offer needs "keep". ' + self.move_help)
            return {"type": "offer", "keep": _as_int(move["keep"], "keep")}
        if kind in ("accept", "walk"):
            return {"type": kind}
        raise IllegalMove("unknown move type %s. %s" % (_short(move["type"]), self.move_help))

    def _apply(self, state, moves):
        seat = state["turn"]
        move = moves[seat]
        other = 1 - seat
        if move["type"] == "offer":
            pie = pie_at(state, state["offers_made"])
            state["offer"] = {"by": seat, "keep": move["keep"], "give": pie - move["keep"], "pie": pie}
            state["offers_made"] += 1
            state["history"].append(copy.deepcopy(state["offer"]))
            state["turn"] = other
        elif move["type"] == "accept":
            offer = state["offer"]
            state["shares"][offer["by"]] = offer["keep"]
            state["shares"][seat] = offer["give"]
            state["done"] = True
            state["outcome"] = "deal"
        else:
            state["done"] = True
            state["outcome"] = "walk"
        self._refresh(state)

    def scores(self, state):
        return [float(s) for s in state["shares"]]

    def render(self, state):
        lines = []
        for index, offer in enumerate(state["history"], 1):
            lines.append(
                "offer %d by seat %d: keeps %d, gives %d (pie %d)"
                % (index, offer["by"], offer["keep"], offer["give"], offer["pie"])
            )
        if state["done"]:
            lines.append("Outcome: %s. Shares: seat 0 = %d, seat 1 = %d"
                         % (state["outcome"], state["shares"][0], state["shares"][1]))
        else:
            if state["next_pie"] is not None:
                lines.append("Next offer would split a pie of %d. Offers left: %d"
                             % (state["next_pie"], state["offers_left"]))
            else:
                lines.append("No offers left: accept the standing offer or walk away.")
            lines.append("To move: seat %d" % state["turn"])
        return "\n".join(lines)


def code_feedback(secret, guess):
    """Return (bulls, cows): right digit in the right place, right digit in the wrong place."""
    bulls = sum(1 for a, b in zip(secret, guess) if a == b)
    cows = len(set(secret) & set(guess)) - bulls
    return bulls, cows


def all_codes(length):
    return ["".join(p) for p in itertools.permutations("0123456789", length)]


class CodeBreak(Game):
    name = "codebreak"
    title = "Code Break"
    summary = "Race to crack one hidden code of distinct digits. Every guess and its feedback is public."
    rules = (
        "The referee hides one secret code made of distinct digits (option length, digits 0 to 9). "
        "Players alternate guessing. After each guess the referee announces bulls (correct digit "
        "in the correct position) and cows (correct digit in the wrong position). All guesses and "
        "feedback are visible to both players, so you can learn from your opponent's guesses. "
        "The first player to guess the exact code wins. If nobody cracks it within option "
        "max_guesses guesses per player, the match is a draw."
    )
    move_help = 'A move is a string of distinct digits with the code length, for example "0471".'
    option_specs = {
        "length": {"type": "int", "default": 4, "min": 3, "max": 4, "help": "digits in the code"},
        "max_guesses": {"type": "int", "default": 10, "min": 1, "max": 20, "help": "guesses per player"},
    }

    def new_state(self, options, rng):
        secret = "".join(rng.sample("0123456789", options["length"]))
        return {
            "length": options["length"],
            "max_guesses": options["max_guesses"],
            "secret": secret,
            "guesses": [],
            "turn": 0,
            "winner": None,
        }

    def is_over(self, state):
        return state["winner"] is not None or len(state["guesses"]) >= 2 * state["max_guesses"]

    def to_move(self, state):
        return [] if self.is_over(state) else [state["turn"]]

    def legal_moves(self, state, seat):
        if self.is_over(state) or seat != state["turn"]:
            return []
        return all_codes(state["length"])

    def canonical(self, move):
        if isinstance(move, int) and not isinstance(move, bool):
            raise IllegalMove("send the guess as a string so leading zeros survive. " + self.move_help)
        if not isinstance(move, str):
            raise IllegalMove("move must be a string. " + self.move_help)
        return move.strip()

    def normalize(self, state, seat, move):
        # Same rule as the base class, without building the full list of codes.
        if seat not in self.to_move(state):
            raise IllegalMove("seat %s has no move to make right now" % seat)
        guess = self.canonical(move)
        ok = (
            len(guess) == state["length"]
            and guess.isascii()
            and guess.isdigit()
            and len(set(guess)) == len(guess)
        )
        if not ok:
            raise IllegalMove("move %s is not legal here. %s" % (_short(move), self.move_help))
        return guess

    def _apply(self, state, moves):
        seat = state["turn"]
        guess = moves[seat]
        bulls, cows = code_feedback(state["secret"], guess)
        state["guesses"].append({"seat": seat, "guess": guess, "bulls": bulls, "cows": cows})
        if bulls == state["length"]:
            state["winner"] = seat
        state["turn"] = 1 - seat

    def scores(self, state):
        if state["winner"] is None:
            return [0.5, 0.5]
        return [1.0, 0.0] if state["winner"] == 0 else [0.0, 1.0]

    def observe(self, state, seat):
        view = copy.deepcopy(state)
        if not self.is_over(state):
            view.pop("secret", None)
        return view

    def render(self, state):
        lines = ["Code length: %d distinct digits" % state["length"]]
        for entry in state["guesses"]:
            lines.append("  seat %d guessed %s: %d bulls, %d cows"
                         % (entry["seat"], entry["guess"], entry["bulls"], entry["cows"]))
        if state["winner"] is not None:
            lines.append("Winner: seat %d. The code was %s" % (state["winner"], state.get("secret", "?")))
        elif "secret" in state:
            lines.append("Nobody cracked it. The code was %s" % state["secret"])
        else:
            lines.append("To move: seat %d" % state["turn"])
        return "\n".join(lines)
