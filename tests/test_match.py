"""The referee: seating, sealed moves, clocks, forfeits, views and replay."""

import json

import pytest

from madang import Match, replay
from madang.errors import (
    Forbidden,
    IllegalMove,
    InvalidRequest,
    MatchFull,
    MatchNotActive,
    NotYourTurn,
)


def started(game, clock=None, **kwargs):
    extra = {"clock": clock} if clock is not None else {}
    match = Match(game, seed=7, **extra, **kwargs)
    match.join("a", "alice")
    match.join("b", "bob")
    return match


def test_lifecycle_and_events():
    match = Match("tictactoe", seed=1)
    assert match.status == "waiting" and match.state is None
    match.join("a", "alice")
    with pytest.raises(Forbidden):
        match.join("a", "alice")
    match.join("b", "bob")
    assert match.status == "active"
    with pytest.raises(MatchFull):
        match.join("c", "carol")
    for seat, cell in ((0, 0), (1, 3), (0, 1), (1, 4), (0, 2)):
        match.submit(seat, cell)
    assert match.status == "finished"
    assert match.result == {"reason": "completed", "winners": [0], "scores": [1.0, 0.0], "forfeit": []}
    kinds = [e["type"] for e in match.events]
    assert kinds == ["created", "joined", "joined", "started"] + ["turn"] * 5 + ["finished"]
    assert [e["seq"] for e in match.events] == list(range(len(match.events)))
    with pytest.raises(MatchNotActive):
        match.submit(1, 5)


def test_turn_order_is_enforced():
    match = started("tictactoe")
    with pytest.raises(NotYourTurn):
        match.submit(1, 0)
    with pytest.raises(IllegalMove):
        match.submit(0, 99)
    match.submit(0, 4)
    with pytest.raises(IllegalMove):
        match.submit(1, 4)
    assert match.status == "active", "an illegal move must not end or advance the match"
    assert match.waiting_on() == [1]


def test_simultaneous_moves_stay_sealed_until_both_are_in():
    match = started("rps", options={"rounds": 1})
    match.submit(0, "rock")
    with pytest.raises(NotYourTurn):
        match.submit(0, "paper")
    for view in (match.observation(1), match.public_view(events_since=0), match.observation(0)):
        assert view["state"]["history"] == [], "a sealed move leaked into the state"
    for event in match.events:
        assert "rock" not in json.dumps(event), "a sealed move leaked into the event log"
    assert match.observation(1)["your_turn"] is True
    assert match.observation(0)["your_turn"] is False
    assert match.events[-1] == {"seq": match.events[-1]["seq"], "t": match.events[-1]["t"],
                                "type": "committed", "seat": 0}
    match.submit(1, "scissors")
    assert match.result["winners"] == [0]
    assert match.events[-2]["moves"] == {"0": "rock", "1": "scissors"}


def test_turn_clock_forfeits_the_late_seat(clock):
    match = started("tictactoe", clock=clock, turn_timeout=10)
    match.submit(0, 0)
    clock.advance(9)
    assert match.tick() is False
    assert match.observation(1)["seconds_left"] == 1.0
    clock.advance(2)
    assert match.tick() is True
    assert match.result["reason"] == "timeout"
    assert match.result["forfeit"] == [1] and match.result["winners"] == [0]


def test_a_late_move_is_refused(clock):
    match = started("tictactoe", clock=clock, turn_timeout=10)
    clock.advance(11)
    with pytest.raises(MatchNotActive):
        match.submit(0, 0)
    assert match.result["forfeit"] == [0]


def test_clock_restarts_every_turn(clock):
    match = started("tictactoe", clock=clock, turn_timeout=10)
    for seat, cell in ((0, 0), (1, 1), (0, 2), (1, 3)):
        clock.advance(8)
        match.submit(seat, cell)
    assert match.status == "active"


def test_both_late_in_a_simultaneous_turn_is_a_draw(clock):
    match = started("dilemma", clock=clock, turn_timeout=5)
    clock.advance(6)
    match.tick()
    assert match.result["forfeit"] == [0, 1] and match.result["winners"] == []


def test_only_the_silent_seat_loses_a_simultaneous_turn(clock):
    match = started("dilemma", clock=clock, turn_timeout=5)
    match.submit(1, "cooperate")
    clock.advance(6)
    match.tick()
    assert match.result["forfeit"] == [0] and match.result["winners"] == [1]


def test_resign_and_cancel():
    match = started("nim")
    match.forfeit(0)
    assert match.result["reason"] == "resign" and match.result["winners"] == [1]
    with pytest.raises(MatchNotActive):
        match.forfeit(1)
    open_match = Match("nim")
    open_match.join("a", "alice")
    open_match.cancel("nobody came")
    assert open_match.status == "cancelled"
    with pytest.raises(MatchFull):
        open_match.join("b", "bob")


def test_table_talk():
    match = started("tictactoe")
    match.submit(0, 4, say="  hello\nthere  ")
    assert match.chat() == [{"seat": 0, "text": "hello there"}]
    with pytest.raises(InvalidRequest):
        match.submit(1, 0, say="x" * 281)
    assert match.waiting_on() == [1], "a rejected message must not consume the move"
    with pytest.raises(InvalidRequest):
        match.submit(1, 0, say=123)
    match.submit(1, 0, say="   ")
    assert len(match.chat()) == 1
    match.say(0, "your move was fine")
    assert match.chat()[-1]["text"] == "your move was fine"
    with pytest.raises(IllegalMove):
        match.submit(0, 4, say="this must not be recorded")
    assert all("must not" not in line["text"] for line in match.chat())


def test_observation_shape():
    match = started("tictactoe")
    obs = match.observation(0)
    assert obs["your_turn"] and obs["legal_moves"] == list(range(9)) and obs["legal_moves_count"] == 9
    assert obs["players"] == ["alice", "bob"] and obs["seat"] == 0 and obs["game"] == "tictactoe"
    other = match.observation(1)
    assert not other["your_turn"] and other["legal_moves"] == [] and other["waiting_on"] == [0]
    with pytest.raises(InvalidRequest):
        match.observation(2)
    assert "To move" in obs["board"]


def test_long_move_lists_are_not_inlined():
    match = started("codebreak")
    obs = match.observation(0)
    assert obs["legal_moves"] is None and obs["legal_moves_count"] == 5040


def test_hidden_information_stays_hidden_until_the_end():
    match = started("codebreak")
    secret = match.state["secret"]
    views = [match.observation(0), match.observation(1), match.public_view(events_since=0)]
    for view in views:
        assert "secret" not in view["state"] and "seed" not in view
        assert secret not in view["board"]
    assert "secret" not in json.dumps(views) and "seed" not in json.dumps(views)
    match.submit(0, secret)
    final = match.public_view()
    assert final["state"]["secret"] == secret and final["seed"] == match.seed


def test_seed_makes_matches_reproducible():
    first, second = started("codebreak"), started("codebreak")
    assert first.state == second.state
    assert Match("codebreak", seed=8).seed == 8
    with pytest.raises(InvalidRequest):
        Match("codebreak", seed="x")


def test_seat_shuffle_is_seeded_and_replayable():
    orders = set()
    for seed in range(20):
        match = Match("codebreak", seed=seed, shuffle_seats=True)
        match.join("a", "alice")
        match.join("b", "bob")
        orders.add(match.players[0]["name"])
        secret = match.state["secret"]
        match.submit(0, secret)
        record = json.loads(json.dumps(match.record()))
        assert replay(record)["secret"] == secret
    assert orders == {"alice", "bob"}


def test_replay_detects_tampering():
    match = started("tictactoe")
    for seat, cell in ((0, 0), (1, 3), (0, 1), (1, 4), (0, 2)):
        match.submit(seat, cell)
    record = json.loads(json.dumps(match.record()))
    replay(record)
    record["events"][4]["moves"] = {"0": 8}
    with pytest.raises((ValueError, IllegalMove)):
        replay(record)


def test_table_talk_is_capped_per_player():
    from madang.errors import LimitExceeded
    from madang.match import MAX_SAYS_PER_SEAT

    match = started("tictactoe")
    for index in range(MAX_SAYS_PER_SEAT):
        match.say(0, "line %d" % index)
    with pytest.raises(LimitExceeded):
        match.say(0, "one too many")
    match.submit(0, 4, say="dropped quietly, the move still counts")
    assert match.waiting_on() == [1]
    assert sum(1 for e in match.events if e["type"] == "say") == MAX_SAYS_PER_SEAT
    match.say(1, "the other seat has its own allowance")


def test_replay_checks_the_result_and_the_players():
    match = started("tictactoe")
    for seat, cell in ((0, 0), (1, 3), (0, 1), (1, 4), (0, 2)):
        match.submit(seat, cell)
    good = json.loads(json.dumps(match.record()))
    replay(good)
    flipped = json.loads(json.dumps(good))
    flipped["result"]["winners"] = [1]
    with pytest.raises(ValueError):
        replay(flipped)
    rescored = json.loads(json.dumps(good))
    rescored["result"]["scores"] = [0.0, 1.0]
    with pytest.raises(ValueError):
        replay(rescored)
    crowded = json.loads(json.dumps(good))
    crowded["players"].append({"id": "c", "name": "carol"})
    with pytest.raises(ValueError):
        replay(crowded)
    unfinished = json.loads(json.dumps(good))
    unfinished["events"] = [e for e in unfinished["events"] if e["type"] != "turn"]
    with pytest.raises(ValueError):
        replay(unfinished)


def test_real_matches_time_their_turns_on_a_monotonic_clock():
    import time

    match = started("tictactoe", turn_timeout=30)
    assert match.timer is time.monotonic
    assert 29 < match.seconds_left() <= 30
    assert match.ended_at is None
    match.forfeit(0)
    assert match.ended_at is not None


def test_listener_is_called_on_every_event_and_cannot_break_the_match():
    match = Match("tictactoe", seed=1)
    seen = []
    match.listener = lambda m: seen.append(m.version)
    match.join("a", "alice")
    match.join("b", "bob")
    match.submit(0, 4)
    assert seen == [2, 3, 4, 5]

    def broken(_match):
        raise RuntimeError("listener bug")

    match.listener = broken
    match.submit(1, 0)
    assert match.waiting_on() == [0]
