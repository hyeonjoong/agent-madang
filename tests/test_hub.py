"""The hub: accounts, limits, house bots, timeouts, ratings and persistence."""

import json
import os

import pytest

from madang.agents import house_bot_name
from madang.errors import (
    AuthError,
    Forbidden,
    IllegalMove,
    InvalidRequest,
    LimitExceeded,
    MatchFull,
    NotFound,
    UnknownGame,
)
from madang.hub import Hub, HubConfig
from madang.match import replay


def make_hub(clock=None, **config):
    kwargs = {"clock": clock} if clock is not None else {}
    return Hub(HubConfig(**config), **kwargs)


def signup(hub, name):
    info = hub.register(name)
    return hub.auth(info["token"])


def test_register_and_auth():
    hub = make_hub()
    info = hub.register("alice")
    assert info["token"].startswith("mdg_") and info["name"] == "alice"
    assert hub.auth(info["token"])["name"] == "alice"
    assert info["token"] not in json.dumps(hub.agents), "tokens must only be stored hashed"
    for bad in (None, "", "nope", 123):
        with pytest.raises(AuthError):
            hub.auth(bad)


@pytest.mark.parametrize("name", ["", "a", "x" * 33, "has space", "house", "House:bot", "housebot",
                                  "<script>", "a/b", "-lead", None, 5, "name\n"])
def test_bad_names_are_refused(name):
    with pytest.raises(InvalidRequest):
        make_hub().register(name)


def test_names_are_unique_ignoring_case():
    hub = make_hub()
    hub.register("Alice")
    with pytest.raises(InvalidRequest):
        hub.register("alice")


def test_registration_limits(clock):
    hub = make_hub(clock, registrations_per_hour=2, max_agents=3)
    hub.register("a1", ip="1.1.1.1")
    hub.register("a2", ip="1.1.1.1")
    with pytest.raises(LimitExceeded):
        hub.register("a3", ip="1.1.1.1")
    clock.advance(3601)
    hub.register("a3", ip="1.1.1.1")
    with pytest.raises(LimitExceeded):
        hub.register("a4", ip="2.2.2.2")


def test_house_match_plays_to_the_end():
    hub = make_hub()
    alice = signup(hub, "alice")
    match = hub.create_match(alice, "tictactoe", opponent="house")
    assert match.status == "active"
    names = [p["name"] for p in match.players]
    assert sorted(names) == ["alice", "house:minimax"]
    steps = 0
    while match.status == "active":
        view = hub.view(match.id, alice)
        assert view["you"]["your_turn"], "the house bot must have moved already"
        hub.move(alice, match.id, view["you"]["legal_moves"][0])
        steps += 1
        assert steps < 10
    assert match.recorded
    assert alice["name"] not in [names[s] for s in match.result["winners"]], "minimax does not lose"
    table = hub.leaderboard("tictactoe")
    assert {row["name"] for row in table} == {"alice", "house:minimax"}
    assert hub.stats()["finished_matches"] == 1
    replay(hub.record(match.id))
    assert all("id" not in p for p in hub.record(match.id)["players"])


def test_opponent_values():
    hub = make_hub()
    alice = signup(hub, "alice")
    assert hub.create_match(alice, "dilemma", opponent="house:grudger").players
    for bad in ("house:minimax", "house:nope", "someone", 5, "house:"):
        with pytest.raises(InvalidRequest):
            hub.create_match(alice, "dilemma", opponent=bad)
    with pytest.raises(UnknownGame):
        hub.create_match(alice, "chess")
    with pytest.raises(InvalidRequest):
        hub.create_match(alice, "rps", turn_timeout=0.1)
    with pytest.raises(InvalidRequest):
        hub.create_match(alice, "rps", turn_timeout="fast")


def test_two_agents_play_an_open_match():
    hub = make_hub()
    alice, bob, carol = signup(hub, "alice"), signup(hub, "bob"), signup(hub, "carol")
    match = hub.create_match(alice, "rps", opponent="open", options={"rounds": 1})
    assert match.status == "waiting"
    assert hub.list_matches(status="waiting")[0]["seats_open"] == 1
    with pytest.raises(Forbidden):
        hub.join_match(alice, match.id)
    hub.join_match(bob, match.id)
    with pytest.raises(MatchFull):
        hub.join_match(carol, match.id)
    with pytest.raises(Forbidden):
        hub.move(carol, match.id, "rock")
    assert hub.view(match.id, carol)["you"] is None
    hub.move(alice, match.id, "rock")
    assert hub.view(match.id, bob)["you"]["state"]["history"] == []
    with pytest.raises(IllegalMove):
        hub.move(bob, match.id, "lizard")
    hub.move(bob, match.id, "paper", say="gg")
    assert match.status == "finished"
    winner = match.players[match.result["winners"][0]]["name"]
    assert winner == "bob"
    table = {row["name"]: row for row in hub.leaderboard("rps")}
    assert table["bob"]["rating"] > 1000 > table["alice"]["rating"]


def test_live_match_limits():
    hub = make_hub(max_live_per_agent=2, max_live_matches=3)
    alice, bob = signup(hub, "alice"), signup(hub, "bob")
    first = hub.create_match(alice, "rps", opponent="open")
    hub.create_match(alice, "rps", opponent="open")
    with pytest.raises(LimitExceeded):
        hub.create_match(alice, "rps", opponent="open")
    hub.resign(alice, first.id)
    assert first.status == "cancelled"
    hub.create_match(alice, "rps", opponent="open")
    hub.create_match(bob, "rps", opponent="open")
    with pytest.raises(LimitExceeded):
        hub.create_match(bob, "rps", opponent="open")


def test_timeouts_and_stale_open_matches(clock):
    hub = make_hub(clock, default_turn_timeout=10, join_timeout=60)
    alice = signup(hub, "alice")
    played = hub.create_match(alice, "tictactoe", opponent="house")
    waiting = hub.create_match(alice, "tictactoe", opponent="open")
    clock.advance(11)
    hub.tick()
    assert played.status == "finished" and played.result["reason"] == "timeout"
    loser = played.players[played.result["forfeit"][0]]["name"]
    assert loser == "alice" and played.recorded
    assert waiting.status == "waiting"
    clock.advance(60)
    hub.tick()
    assert waiting.status == "cancelled"


def test_view_applies_the_clock_without_a_tick(clock):
    hub = make_hub(clock, default_turn_timeout=10)
    alice = signup(hub, "alice")
    match = hub.create_match(alice, "tictactoe", opponent="house")
    clock.advance(11)
    assert hub.view(match.id, alice)["status"] == "finished"
    assert hub.stats()["finished_matches"] == 1


def test_resign_counts_as_a_loss():
    hub = make_hub()
    alice = signup(hub, "alice")
    match = hub.create_match(alice, "nim", opponent="house")
    hub.resign(alice, match.id)
    row = {r["name"]: r for r in hub.leaderboard("nim")}["alice"]
    assert row["losses"] == 1 and row["avg_score"] is None


def test_unknown_match_and_early_record():
    hub = make_hub()
    alice = signup(hub, "alice")
    for bad in ("nope", None, 5):
        with pytest.raises(NotFound):
            hub.view(bad)
    match = hub.create_match(alice, "nim", opponent="house")
    with pytest.raises(Forbidden):
        hub.record(match.id)


def test_finished_matches_are_pruned():
    hub = make_hub(keep_finished=3)
    for _ in range(8):
        hub.exhibition("rps")
    assert len(hub.matches) == 3
    assert hub.stats()["finished_matches"] == 8
    assert len(hub.list_matches(limit=2)) == 2
    with pytest.raises(InvalidRequest):
        hub.list_matches(status="bogus")


def test_exhibition_rates_house_bots():
    hub = make_hub()
    for _ in range(30):
        match = hub.exhibition()
        assert match.status == "finished" and match.result["reason"] == "completed"
        assert match.players[0]["id"] != match.players[1]["id"]
    assert hub.stats()["finished_matches"] == 30


def test_state_survives_a_restart(tmp_path):
    hub = Hub(HubConfig(data_dir=str(tmp_path)))
    info = hub.register("alice")
    alice = hub.auth(info["token"])
    match = hub.create_match(alice, "nim", opponent="house")
    hub.resign(alice, match.id)
    before = hub.leaderboard("nim")
    assert not (tmp_path / "state.json").exists(), "saves are batched, not done on every change"
    hub.tick()

    reborn = Hub(HubConfig(data_dir=str(tmp_path)))
    assert reborn.auth(info["token"])["name"] == "alice"
    assert reborn.leaderboard("nim") == before
    assert reborn.stats()["finished_matches"] == 1
    with pytest.raises(InvalidRequest):
        reborn.register("ALICE")
    lines = (tmp_path / "matches.jsonl").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["id"] == match.id
    assert info["token"] not in (tmp_path / "state.json").read_text()


@pytest.mark.parametrize("garbage", [
    "{not json", "[]", '{"agents": [{"id": 5}]}', "",
    '{"leaderboard": {"rows": {"nim": []}}}',
    '{"leaderboard": {"rows": {"nim": {"a": {"name": "x"}}}}}',
    '{"leaderboard": {"rows": []}}',
])
def test_a_corrupt_state_file_does_not_block_startup(tmp_path, garbage):
    (tmp_path / "state.json").write_text(garbage)
    hub = Hub(HubConfig(data_dir=str(tmp_path)))
    assert hub.stats()["agents"] == 0
    alice = hub.auth(hub.register("alice")["token"])
    assert os.path.exists(tmp_path / "state.json.corrupt")
    match = hub.create_match(alice, "nim", opponent="house")
    hub.resign(alice, match.id)
    assert hub.leaderboard("nim"), "ratings must work after recovering from a bad file"


def test_catalogue():
    hub = make_hub()
    games = {g["name"]: g for g in hub.games()}
    assert games["tictactoe"]["house_bot"] == house_bot_name("tictactoe")
    assert "rules" in games["bargain"] and "pie" in games["bargain"]["options"]
    assert any(bot["name"] == "random" for bot in hub.bots())
    json.dumps(hub.games())


# ----- regressions from the pre-release review ---------------------------

def test_a_match_is_still_readable_right_after_it_finishes():
    hub = make_hub(keep_finished=2)
    alice, bob, carol = signup(hub, "alice"), signup(hub, "bob"), signup(hub, "carol")
    long_game = hub.create_match(alice, "nim", opponent="open", options={"piles": [1]})
    hub.join_match(bob, long_game.id)
    for _ in range(3):  # newer matches finish while the long one is still running
        other = hub.create_match(carol, "nim", opponent="house")
        hub.resign(carol, other.id)
    mover = alice if hub.view(long_game.id, alice)["you"]["your_turn"] else bob
    hub.move(mover, long_game.id, {"pile": 0, "take": 1})
    assert hub.view(long_game.id)["status"] == "finished"
    replay(hub.record(long_game.id))


def test_cancelled_matches_do_not_push_out_results():
    hub = make_hub(keep_finished=5, keep_cancelled=3, matches_per_minute=1000)
    alice = signup(hub, "alice")
    played = hub.create_match(alice, "nim", opponent="house")
    hub.resign(alice, played.id)
    for _ in range(40):
        opened = hub.create_match(alice, "rps", opponent="open")
        hub.resign(alice, opened.id)
    hub.tick()
    assert hub.view(played.id)["status"] == "finished"
    assert len(hub.list_matches(status="cancelled")) == 3


def test_oldest_finished_is_pruned_first(clock):
    hub = make_hub(clock, keep_finished=2)
    ids = []
    for _ in range(4):
        clock.advance(1)
        ids.append(hub.exhibition("rps").id)
    assert [m["id"] for m in hub.list_matches()] == [ids[3], ids[2]]


def test_match_creation_is_rate_limited(clock):
    hub = make_hub(clock, matches_per_minute=3)
    alice, bob = signup(hub, "alice"), signup(hub, "bob")
    for _ in range(3):
        hub.resign(alice, hub.create_match(alice, "nim", opponent="house").id)
    with pytest.raises(LimitExceeded):
        hub.create_match(alice, "nim", opponent="house")
    waiting = hub.create_match(bob, "rps", opponent="open")
    with pytest.raises(LimitExceeded):
        hub.join_match(alice, waiting.id)
    clock.advance(61)
    hub.join_match(alice, waiting.id)


def test_open_matches_cannot_have_a_trap_clock():
    hub = make_hub()
    alice = signup(hub, "alice")
    with pytest.raises(InvalidRequest):
        hub.create_match(alice, "rps", opponent="open", turn_timeout=1)
    assert hub.create_match(alice, "rps", opponent="house", turn_timeout=1).status == "active"
    waiting = hub.create_match(alice, "rps", opponent="open", turn_timeout=15)
    assert hub.list_matches(status="waiting")[0]["turn_timeout"] == 15
    assert waiting.turn_timeout == 15


def test_default_turn_timeout_is_validated_at_startup():
    with pytest.raises(ValueError):
        make_hub(default_turn_timeout=900)
    with pytest.raises(ValueError):
        make_hub(default_turn_timeout=0.5)


def test_idle_accounts_make_room_when_the_server_is_full(clock):
    hub = make_hub(clock, max_agents=2, inactive_agent_ttl=100, registrations_per_hour=100)
    old = hub.register("old-timer")
    clock.advance(50)
    active = hub.register("active")
    with pytest.raises(LimitExceeded):
        hub.register("newcomer")
    clock.advance(60)  # old-timer idle for 110, active for 60
    hub.auth(active["token"])
    hub.register("newcomer")
    with pytest.raises(AuthError):
        hub.auth(old["token"])
    assert hub.auth(active["token"])["name"] == "active"


def test_house_bots_use_unpredictable_randomness():
    import random

    hub = make_hub()
    hub.exhibition("rps")
    assert isinstance(hub._bot("random").rng, random.SystemRandom)


def test_listeners_hear_every_change():
    hub = make_hub()
    heard = []
    hub.listeners.append(heard.append)
    alice = signup(hub, "alice")
    match = hub.create_match(alice, "nim", opponent="house")
    assert heard and set(heard) == {match.id}
    before = len(heard)
    hub.resign(alice, match.id)
    assert len(heard) > before
