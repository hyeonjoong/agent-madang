"""Rule-book invariants, checked on many random playouts of every game."""

import copy
import json
import random

import pytest

from madang import game_names, get_game, register_game
from madang.errors import IllegalMove, InvalidOptions, UnknownGame
from madang.games.board import four_winner
from madang.games.social import code_feedback, pie_at

GAMES = game_names()


def playout(name, seed, options=None):
    """Play random legal moves to the end, asserting invariants at every step."""
    game = get_game(name)
    rng = random.Random(seed)
    state = game.new_state(game.resolve_options(options), random.Random(seed))
    turns = 0
    while not game.is_over(state):
        assert json.loads(json.dumps(state)) == state, "state must survive a JSON round trip"
        seats = game.to_move(state)
        assert seats, "a running game must be waiting on someone"
        moves = {}
        for seat in seats:
            legal = game.legal_moves(state, seat)
            assert legal, "a seat that must move needs at least one legal move"
            # legal moves must be computable from what the seat can see
            assert game.legal_moves(game.observe(state, seat), seat) == legal
            moves[seat] = rng.choice(legal)
        for idle in set(range(game.players)) - set(seats):
            assert game.legal_moves(state, idle) == []
        before = copy.deepcopy(state)
        state = game.step(state, moves)
        assert before == copy.deepcopy(before) and before is not state
        turns += 1
        assert turns < 5000
    assert game.to_move(state) == []
    scores = game.scores(state)
    assert len(scores) == game.players and all(isinstance(s, float) for s in scores)
    assert isinstance(game.render(game.observe(state, None)), str)
    return state


@pytest.mark.parametrize("name", GAMES)
def test_random_playouts_hold_invariants(name):
    for seed in range(60):
        playout(name, seed)


@pytest.mark.parametrize("name", GAMES)
def test_step_does_not_mutate_input(name):
    game = get_game(name)
    state = game.new_state(game.resolve_options(None), random.Random(1))
    snapshot = copy.deepcopy(state)
    moves = {seat: game.legal_moves(state, seat)[0] for seat in game.to_move(state)}
    game.step(state, moves)
    assert state == snapshot


@pytest.mark.parametrize("name", GAMES)
def test_same_seed_same_start(name):
    game = get_game(name)
    options = game.resolve_options(None)
    assert game.new_state(options, random.Random(42)) == game.new_state(options, random.Random(42))


@pytest.mark.parametrize("name", GAMES)
def test_garbage_moves_are_rejected_not_crashing(name):
    game = get_game(name)
    state = game.new_state(game.resolve_options(None), random.Random(3))
    seat = game.to_move(state)[0]
    for junk in (None, True, -1, 99, 3.7, "", "nonsense", [], {}, {"type": "offer"}, {"pile": "x", "take": 1},
                 [1, 2, 3], "12", "1123", {"type": "offer", "keep": 10 ** 9}, {"type": "walk"}):
        try:
            game.normalize(state, seat, junk)
        except IllegalMove:
            continue
        # Anything accepted must really be legal.
        assert game.canonical(junk) in game.legal_moves(state, seat)


@pytest.mark.parametrize("name", GAMES)
def test_wrong_seat_cannot_move(name):
    game = get_game(name)
    state = game.new_state(game.resolve_options(None), random.Random(3))
    if len(game.to_move(state)) == game.players:
        pytest.skip("simultaneous game")
    idle = 1 - game.to_move(state)[0]
    with pytest.raises(IllegalMove):
        game.normalize(state, idle, 0)
    with pytest.raises(IllegalMove):
        game.step(state, {idle: 0})


def test_options_validation():
    rps = get_game("rps")
    assert rps.resolve_options({"rounds": 3}) == {"rounds": 3}
    assert rps.resolve_options({"rounds": 3.0}) == {"rounds": 3}
    for bad in ({"rounds": 0}, {"rounds": 26}, {"rounds": "5"}, {"rounds": True}, {"rounds": 2.5},
                {"nope": 1}, [1], "x"):
        with pytest.raises(InvalidOptions):
            rps.resolve_options(bad)
    nim = get_game("nim")
    assert nim.resolve_options({"piles": [1, 2]}) == {"piles": [1, 2]}
    for bad in ({"piles": []}, {"piles": [0]}, {"piles": [16]}, {"piles": [1] * 6}, {"piles": 3}, {"piles": ["a"]}):
        with pytest.raises(InvalidOptions):
            nim.resolve_options(bad)
    bargain = get_game("bargain")
    for bad in ({"discount": 0}, {"discount": 1.5}, {"discount": float("nan")}, {"pie": 1}):
        with pytest.raises(InvalidOptions):
            bargain.resolve_options(bad)


def test_registry():
    with pytest.raises(UnknownGame):
        get_game("chess")
    with pytest.raises(UnknownGame):
        get_game(None)
    with pytest.raises(ValueError):
        register_game(get_game("rps"))


def test_rps_scoring_and_aliases():
    game = get_game("rps")
    state = game.new_state({"rounds": 3}, random.Random(0))
    state = game.step(state, {0: "R", 1: " scissors "})
    state = game.step(state, {0: "p", 1: "paper"})
    state = game.step(state, {0: "rock", 1: "paper"})
    assert state["wins"] == [1, 1] and game.is_over(state)
    assert state["history"][0] == ["rock", "scissors"]


def test_dilemma_payoffs():
    game = get_game("dilemma")
    state = game.new_state({"rounds": 4}, random.Random(0))
    for a, b in (("c", "c"), ("d", "c"), ("c", "d"), ("d", "d")):
        state = game.step(state, {0: a, 1: b})
    assert state["totals"] == [3 + 5 + 0 + 1, 3 + 0 + 5 + 1]


def test_tictactoe_win_and_draw():
    game = get_game("tictactoe")
    state = game.new_state({}, random.Random(0))
    for cell in (0, 3, 1, 4, 2):
        state = game.step(state, {state["turn"]: cell})
    assert state["winner"] == 0 and game.scores(state) == [1.0, 0.0]
    with pytest.raises(IllegalMove):
        game.step(state, {1: 5})
    state = game.new_state({}, random.Random(0))
    for cell in (0, 1, 2, 4, 3, 5, 7, 6, 8):
        state = game.step(state, {state["turn"]: cell})
    assert state["winner"] is None and game.is_over(state) and game.scores(state) == [0.5, 0.5]
    state = game.new_state({}, random.Random(0))
    state = game.step(state, {0: 4})
    with pytest.raises(IllegalMove):
        game.step(state, {1: 4})


def test_nim_last_stone_wins():
    game = get_game("nim")
    state = game.new_state({"piles": [1, 2]}, random.Random(0))
    state = game.step(state, {0: {"pile": 1, "take": 2}})
    with pytest.raises(IllegalMove):
        game.step(state, {1: {"pile": 1, "take": 1}})
    with pytest.raises(IllegalMove):
        game.step(state, {1: {"pile": 0, "take": 2}})
    state = game.step(state, {1: [0, 1]})
    assert state["winner"] == 1 and game.scores(state) == [0.0, 1.0]


def test_four_in_a_row_detection():
    assert four_winner([[0, 0, 0, 0], [], [], [], [], [], []], 6) == 0
    assert four_winner([[1], [1], [1], [1], [], [], []], 6) == 1
    diagonal = [[0], [1, 0], [1, 1, 0], [1, 1, 1, 0], [], [], []]
    assert four_winner(diagonal, 6) == 0
    anti = [[1, 1, 1, 0], [1, 1, 0], [1, 0], [0], [], [], []]
    assert four_winner(anti, 6) == 0
    assert four_winner([[0, 0, 0], [1, 1, 1], [0], [], [], [], []], 6) is None
    game = get_game("fourinarow")
    state = game.new_state({}, random.Random(0))
    for _ in range(6):
        state = game.step(state, {state["turn"]: 0})
    assert 0 not in game.legal_moves(state, state["turn"])
    with pytest.raises(IllegalMove):
        game.step(state, {state["turn"]: 0})


def test_bargain_flow():
    game = get_game("bargain")
    options = game.resolve_options({"pie": 100, "max_offers": 2, "discount": 0.5})
    state = game.new_state(options, random.Random(0))
    assert {"type": "accept"} not in game.legal_moves(state, 0)
    with pytest.raises(IllegalMove):
        game.step(state, {0: {"type": "offer", "keep": 101}})
    state = game.step(state, {0: {"type": "offer", "keep": 80}})
    assert state["offer"] == {"by": 0, "keep": 80, "give": 20, "pie": 100}
    assert state["next_pie"] == 50 == pie_at(state, 1)
    state = game.step(state, {1: {"type": "offer", "keep": 30}})
    assert state["offer"]["pie"] == 50 and state["offer"]["give"] == 20 and state["next_pie"] is None
    assert game.legal_moves(state, 0) == [{"type": "accept"}, {"type": "walk"}]
    deal = game.step(state, {0: "accept"})
    assert deal["shares"] == [20, 30] and deal["outcome"] == "deal"
    walk = game.step(state, {0: {"type": "walk"}})
    assert walk["shares"] == [0, 0] and game.scores(walk) == [0.0, 0.0]


def test_codebreak_feedback_and_secrecy():
    assert code_feedback("1234", "1234") == (4, 0)
    assert code_feedback("1234", "4321") == (0, 4)
    assert code_feedback("1234", "1325") == (1, 2)
    assert code_feedback("1234", "5678") == (0, 0)
    game = get_game("codebreak")
    state = game.new_state(game.resolve_options(None), random.Random(5))
    secret = state["secret"]
    for seat in (0, 1, None):
        assert "secret" not in game.observe(state, seat)
        assert secret not in json.dumps(game.observe(state, seat))
    for junk in ("123", "12345", "1123", "12a4", 1234, "\u0661\u0662\u0663\u0664"):
        with pytest.raises(IllegalMove):
            game.normalize(state, 0, junk)
    wrong = next(c for c in ("0123", "4567") if c != secret)
    state = game.step(state, {0: wrong})
    assert state["winner"] is None
    state = game.step(state, {1: secret})
    assert state["winner"] == 1
    assert game.observe(state, 0)["secret"] == secret


def test_codebreak_runs_out_as_a_draw():
    game = get_game("codebreak")
    state = game.new_state(game.resolve_options({"max_guesses": 1}), random.Random(5))
    wrong = [c for c in ("0123", "4567", "0246") if c != state["secret"]]
    state = game.step(state, {0: wrong[0]})
    state = game.step(state, {1: wrong[1]})
    assert game.is_over(state) and game.scores(state) == [0.5, 0.5]


@pytest.mark.parametrize("junk", ["--5", "\u00b2", "9" * 5000, "-", "1e3", " 4 4 ", "\ud800"])
def test_number_like_garbage_is_an_illegal_move_not_a_crash(junk):
    for name in ("tictactoe", "fourinarow"):
        game = get_game(name)
        state = game.new_state(game.resolve_options(None), random.Random(1))
        with pytest.raises(IllegalMove):
            game.normalize(state, 0, junk)
    nim = get_game("nim")
    with pytest.raises(IllegalMove):
        nim.normalize(nim.new_state(nim.resolve_options(None), random.Random(1)), 0, {"pile": junk, "take": 1})
    bargain = get_game("bargain")
    with pytest.raises(IllegalMove):
        bargain.normalize(bargain.new_state(bargain.resolve_options(None), random.Random(1)), 0,
                          {"type": "offer", "keep": junk})


def test_digit_strings_still_work_as_integer_moves():
    game = get_game("tictactoe")
    state = game.new_state({}, random.Random(1))
    assert game.normalize(state, 0, " 4 ") == 4 and game.normalize(state, 0, 4.0) == 4


def test_extreme_option_values_are_rejected_cleanly():
    bargain = get_game("bargain")
    for bad in ({"discount": 10 ** 400}, {"pie": 10 ** 400}, {"\ud800": 1}, {"discount": "0.5"}):
        with pytest.raises(InvalidOptions) as caught:
            bargain.resolve_options(bad)
        caught.value.message.encode("utf-8")  # the message must always be encodable


def test_moves_must_match_in_type_not_only_in_value():
    from madang.game import Game

    class Plain(Game):  # a game that does not override canonical()
        name = "plain"

        def to_move(self, state):
            return [0]

        def legal_moves(self, state, seat):
            return [1, 2, 3]

    game = Plain()
    assert game.normalize({}, 0, 3) == 3
    for sneaky in (True, 1.0, 3.0, "3", [3]):
        with pytest.raises(IllegalMove):
            game.normalize({}, 0, sneaky)
