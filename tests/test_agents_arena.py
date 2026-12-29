"""Built-in bots, local matches, tournaments and ratings."""

import pytest

from madang import (
    BOTS,
    Agent,
    FunctionAgent,
    Leaderboard,
    RandomAgent,
    Reply,
    bots_for,
    game_names,
    house_bot_name,
    make_bot,
    play_match,
    replay,
    tournament,
)
from madang.rating import expected_score


@pytest.mark.parametrize("game", game_names())
def test_every_bot_finishes_every_game_it_supports(game):
    for first in bots_for(game):
        for second in bots_for(game):
            for seed in range(3):
                match = play_match(game, [make_bot(first, seed), make_bot(second, seed + 1)], seed=seed)
                assert match.status == "finished" and match.result["reason"] == "completed", (first, second)
                replay(match.record())


def test_every_game_has_a_house_bot_and_two_bots():
    for game in game_names():
        assert house_bot_name(game) in bots_for(game)
        assert len(bots_for(game)) >= 2
    assert set(BOTS["random"].games or game_names()) == set(game_names())
    with pytest.raises(KeyError):
        make_bot("nope")


def test_minimax_never_loses():
    for seed in range(40):
        as_first = play_match("tictactoe", [make_bot("minimax", seed), RandomAgent(seed)], seed=seed)
        as_second = play_match("tictactoe", [RandomAgent(seed), make_bot("minimax", seed)], seed=seed)
        assert 1 not in as_first.result["winners"]
        assert 0 not in as_second.result["winners"]
    mirror = play_match("tictactoe", [make_bot("minimax", 1), make_bot("minimax", 2)], seed=1)
    assert mirror.result["winners"] == []


def test_nim_optimal_wins_from_a_winning_start():
    for seed in range(20):
        match = play_match("nim", [make_bot("nim_optimal"), RandomAgent(seed)], seed=seed)
        assert match.result["winners"] == [0]  # 3 xor 4 xor 5 is not zero: the first player wins
    zero_sum = play_match("nim", [make_bot("nim_optimal"), make_bot("nim_optimal")],
                          options={"piles": [2, 2]}, seed=1)
    assert zero_sum.result["winners"] == [1]


def test_solver_beats_random_at_codebreak():
    wins = 0
    for seed in range(10):
        match = play_match("codebreak", [make_bot("solver", seed), RandomAgent(seed)], seed=seed)
        wins += match.result["winners"] == [0]
    assert wins >= 9


def test_tit_for_tat_mirrors():
    match = play_match("dilemma", [make_bot("tit_for_tat"), make_bot("always_defect")], seed=1)
    history = match.state["history"]
    assert history[0] == ["cooperate", "defect"]
    assert all(round_ == ["defect", "defect"] for round_ in history[1:])


def test_fair_bargainers_split_evenly():
    match = play_match("bargain", [make_bot("fair"), make_bot("fair")], seed=1)
    assert match.state["outcome"] == "deal" and match.state["shares"] == [50, 50]
    assert match.result["winners"] == []


def test_a_crashing_agent_forfeits_without_raising():
    class Broken(Agent):
        name = "broken"

        def act(self, obs):
            raise RuntimeError("boom")

    match = play_match("tictactoe", [Broken(), RandomAgent(1)], seed=1)
    assert match.result["reason"] == "error" and match.result["winners"] == [1]
    assert "boom" in match.result["detail"]


def test_an_illegal_move_forfeits_locally():
    cheat = FunctionAgent(lambda obs: 99, name="cheat")
    match = play_match("tictactoe", [RandomAgent(1), cheat], seed=1)
    assert match.result["reason"] == "illegal_move" and match.result["winners"] == [0]


def test_reply_carries_table_talk():
    talker = FunctionAgent(lambda obs: Reply(obs["legal_moves"][0], say="hi"), name="talker")
    events = []
    match = play_match("tictactoe", [talker, RandomAgent(1)], seed=1, on_event=events.append)
    assert match.chat()[0] == {"seat": 0, "text": "hi"}
    assert events == match.events


def test_wrong_number_of_agents():
    with pytest.raises(ValueError):
        play_match("tictactoe", [RandomAgent(1)])


def test_tournament_table():
    agents = {name: make_bot(name, 1) for name in bots_for("dilemma")}
    result = tournament("dilemma", agents, rounds=2, seed=3)
    n = len(agents)
    assert len(result.matches) == 2 * n * (n - 1)
    table = result.table()
    assert [row["rank"] for row in table] == list(range(1, n + 1))
    assert all(row["played"] == 4 * (n - 1) for row in table)
    assert sum(r["wins"] for r in table) == sum(r["losses"] for r in table)
    assert abs(sum(row["rating"] for row in table) - 1000 * n) < 0.5, "Elo must be zero sum"
    assert "rating" in result.format()
    again = tournament("dilemma", {name: make_bot(name, 1) for name in bots_for("dilemma")}, rounds=2, seed=3)
    assert again.table() == table, "same seed, same tournament"
    with pytest.raises(ValueError):
        tournament("dilemma", {"solo": make_bot("random")})


def test_elo_math():
    assert expected_score(1000, 1000) == 0.5
    assert expected_score(1400, 1000) > 0.9
    board = Leaderboard()
    board.record("g", ["a", "b"], ["A", "B"], [0], [1.0, 0.0])
    a, b = board.rows["g"]["a"], board.rows["g"]["b"]
    assert a["rating"] == 1012 and b["rating"] == 988
    board.record("g", ["a", "b"], ["A", "B"], [], None)
    assert a["draws"] == 1 and a["rating"] < 1012 and a["scored"] == 1
    board.record("g", ["a", "a"], ["A", "A"], [0])
    assert a["played"] == 2, "self-play is ignored"
    restored = Leaderboard.from_dict(board.to_dict())
    assert restored.table("g") == board.table("g")
    assert board.table("missing") == []


def test_unparseable_moves_forfeit_instead_of_raising():
    for junk in ("--5", "9" * 5000, {"a": {"b": []}}, None, float("nan")):
        match = play_match("tictactoe", [FunctionAgent(lambda obs, j=junk: j, name="junk"), RandomAgent(1)], seed=1)
        assert match.status == "finished" and match.result["winners"] == [1], junk
