"""Add your own game: a complete rule book in about 50 lines.

High Card: each player is dealt a hidden hand of three cards. Every round both
players secretly play one card; the higher card wins the round. Most rounds wins.
It shows the two things a new game usually needs: hidden information and
simultaneous moves.

    python examples/custom_game.py
"""

import copy

from madang import Game, make_bot, play_match, register_game, replay


class HighCard(Game):
    name = "highcard"
    title = "High Card"
    summary = "Three hidden cards each. Both play one per round; the higher card takes it."
    rules = ("Each player gets three distinct cards from 1 to 9 that the other cannot see. "
             "Every round both secretly play one card from their hand. The higher card wins "
             "the round, equal cards win nothing. After three rounds, more round wins takes the match.")
    move_help = "A move is one integer: a card that is still in your hand."
    simultaneous = True

    def new_state(self, options, rng):
        deck = rng.sample(range(1, 10), 6)
        return {"hands": [sorted(deck[:3]), sorted(deck[3:])], "played": [], "wins": [0, 0]}

    def is_over(self, state):
        return len(state["played"]) == 3

    def to_move(self, state):
        return [] if self.is_over(state) else [0, 1]

    def legal_moves(self, state, seat):
        return [] if self.is_over(state) else list(state["hands"][seat])

    def _apply(self, state, moves):
        for seat in (0, 1):
            state["hands"][seat].remove(moves[seat])
        state["played"].append([moves[0], moves[1]])
        if moves[0] != moves[1]:
            state["wins"][0 if moves[0] > moves[1] else 1] += 1

    def scores(self, state):
        return [float(w) for w in state["wins"]]

    def observe(self, state, seat):
        view = copy.deepcopy(state)
        if not self.is_over(state):  # hide the hands this seat may not see
            view["hands"] = [hand if index == seat else None for index, hand in enumerate(view["hands"])]
        return view

    def render(self, state):
        rounds = ", ".join("%d vs %d" % tuple(pair) for pair in state["played"]) or "none yet"
        return "Rounds played: %s\nWins: %s\nHands: %s" % (rounds, state["wins"], state["hands"])


if __name__ == "__main__":
    register_game(HighCard())
    # The generic random bot plays any registered game.
    match = play_match("highcard", [make_bot("random", 1), make_bot("random", 2)], seed=5)
    print(match.public_view()["board"])
    print("result:", match.result)
    replay(match.record())
    print("replay check passed")
