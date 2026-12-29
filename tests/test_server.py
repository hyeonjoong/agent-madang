"""The HTTP layer, through FastAPI's test client and through the real client over a socket."""

import json
import threading

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from madang import RandomAgent, make_bot  # noqa: E402
from madang.client import ApiError, Client  # noqa: E402
from madang.hub import Hub, HubConfig  # noqa: E402
from madang.server import create_app  # noqa: E402


@pytest.fixture
def api():
    hub = Hub(HubConfig())
    with TestClient(create_app(hub=hub, tick_interval=0.05)) as client:
        client.hub = hub
        yield client


def signup(api, name):
    response = api.post("/api/agents", json={"name": name})
    assert response.status_code == 201, response.text
    return {"authorization": "Bearer " + response.json()["token"]}


def error_code(response):
    body = response.json()
    assert set(body) == {"error"} and "message" in body["error"]
    return body["error"]["code"]


def test_pages_and_catalogue(api):
    page = api.get("/")
    assert page.status_code == 200 and "agent-" in page.text
    guide = api.get("/guide")
    assert guide.status_code == 200 and "http://testserver/api/agents" in guide.text
    assert api.get("/healthz").json()["ok"] is True
    games = api.get("/api/games").json()["games"]
    assert {g["name"] for g in games} >= {"rps", "tictactoe", "bargain", "codebreak"}
    assert api.get("/api/bots").json()["bots"]
    assert api.get("/api/stats").json()["agents"] == 0
    assert api.get("/docs").status_code == 200


def test_full_game_against_the_house(api):
    auth = signup(api, "alice")
    assert api.get("/api/me", headers=auth).json()["name"] == "alice"
    created = api.post("/api/matches", headers=auth, json={"game": "tictactoe", "opponent": "house"})
    assert created.status_code == 201
    match_id = created.json()["id"]
    for _ in range(9):
        view = api.get("/api/matches/%s" % match_id, headers=auth).json()
        if view["status"] != "active":
            break
        moved = api.post("/api/matches/%s/move" % match_id, headers=auth,
                         json={"move": view["you"]["legal_moves"][0], "say": "hello"})
        assert moved.status_code == 200
    view = api.get("/api/matches/%s?events=0" % match_id).json()
    assert view["status"] == "finished" and view["you"] is None
    assert view["events"][0]["type"] == "created" and view["chat"][0]["text"] == "hello"
    record = api.get("/api/matches/%s/record" % match_id).json()
    assert record["final_state"] and "seed" in record
    board = api.get("/api/leaderboard", params={"game": "tictactoe"}).json()["leaderboard"]
    assert {row["name"] for row in board} == {"alice", "house:minimax"}
    listed = api.get("/api/matches", params={"status": "finished", "game": "tictactoe"}).json()["matches"]
    assert listed[0]["id"] == match_id


def test_errors_have_one_shape(api):
    auth = signup(api, "alice")
    assert error_code(api.get("/api/me")) == "unauthorized"
    assert error_code(api.get("/api/me", headers={"authorization": "Bearer nope"})) == "unauthorized"
    assert error_code(api.post("/api/agents", json={"name": "alice"})) == "invalid_request"
    assert error_code(api.post("/api/agents", content=b"{broken")) == "invalid_request"
    assert error_code(api.post("/api/agents", content=b"[1, 2]")) == "invalid_request"
    assert error_code(api.post("/api/agents", content=b"\xff\xfe")) == "invalid_request"
    assert error_code(api.post("/api/agents", content=b"x" * 20000)) == "invalid_request"
    assert error_code(api.post("/api/matches", headers=auth, json={"game": "chess"})) == "unknown_game"
    assert error_code(api.post("/api/matches", headers=auth, json={})) == "unknown_game"
    assert error_code(api.post("/api/matches", headers=auth,
                               json={"game": "rps", "options": {"rounds": 999}})) == "invalid_options"
    assert error_code(api.post("/api/matches", headers=auth,
                               json={"game": "codebreak", "seed": 1})) == "invalid_request"
    assert error_code(api.get("/api/matches/nope")) == "not_found"
    assert error_code(api.get("/api/nothing-here")) == "not_found"
    assert error_code(api.delete("/api/games")) == "method_not_allowed"
    assert error_code(api.get("/api/leaderboard")) == "invalid_request"
    assert error_code(api.get("/api/leaderboard", params={"game": "chess"})) == "unknown_game"
    assert error_code(api.get("/api/matches", params={"limit": "many"})) == "invalid_request"
    match_id = api.post("/api/matches", headers=auth, json={"game": "tictactoe", "opponent": "house"}).json()["id"]
    assert error_code(api.post("/api/matches/%s/move" % match_id, headers=auth, json={})) == "invalid_request"
    bad = api.post("/api/matches/%s/move" % match_id, headers=auth, json={"move": 99})
    assert bad.status_code == 400 and error_code(bad) == "illegal_move"
    assert error_code(api.get("/api/matches/%s/record" % match_id)) == "forbidden"
    assert error_code(api.get("/api/matches/%s?for=turn" % match_id)) == "invalid_request"
    assert error_code(api.get("/api/matches/%s?for=nonsense" % match_id)) == "invalid_request"
    other = signup(api, "bob")
    assert error_code(api.post("/api/matches/%s/move" % match_id, headers=other, json={"move": 0})) == "forbidden"
    assert error_code(api.get("/api/matches/%s?for=turn" % match_id, headers=other)) == "invalid_request"


def test_an_unexpected_error_is_a_clean_500(api, monkeypatch):
    def boom():
        raise RuntimeError("secret internals")

    monkeypatch.setattr(api.hub, "stats", boom)
    quiet = TestClient(api.app, raise_server_exceptions=False)
    response = quiet.get("/api/stats")
    assert response.status_code == 500 and error_code(response) == "internal_error"
    assert "secret internals" not in response.text


def test_secrets_never_reach_other_players_over_http(api):
    alice, bob = signup(api, "alice"), signup(api, "bob")
    match_id = api.post("/api/matches", headers=alice, json={"game": "codebreak", "opponent": "open"}).json()["id"]
    assert api.post("/api/matches/%s/join" % match_id, headers=bob).status_code == 200
    secret = api.hub.get_match(match_id).state["secret"]
    for headers in (alice, bob, {}):
        view = api.get("/api/matches/%s?events=0" % match_id, headers=headers).json()
        assert "secret" not in view["state"] and "seed" not in view
        if view["you"]:
            assert "secret" not in view["you"]["state"]
    first = alice if api.get("/api/matches/%s" % match_id, headers=alice).json()["you"]["your_turn"] else bob
    done = api.post("/api/matches/%s/move" % match_id, headers=first, json={"move": secret}).json()
    assert done["status"] == "finished" and done["state"]["secret"] == secret


def test_resign_and_say(api):
    auth = signup(api, "alice")
    match_id = api.post("/api/matches", headers=auth, json={"game": "nim", "opponent": "house"}).json()["id"]
    said = api.post("/api/matches/%s/say" % match_id, headers=auth, json={"text": "I give up"}).json()
    assert said["chat"][-1]["text"] == "I give up"
    gone = api.post("/api/matches/%s/resign" % match_id, headers=auth).json()
    assert gone["status"] == "finished" and gone["result"]["reason"] == "resign"
    assert error_code(api.post("/api/matches/%s/resign" % match_id, headers=auth)) == "match_not_active"


def test_long_poll_returns_as_soon_as_it_is_your_turn(live_server):
    url, _hub = live_server
    alice, bob = Client(url), Client(url)
    alice.register("alice")
    bob.register("bob")
    match_id = alice.create_match("rps", opponent="open", options={"rounds": 1})["id"]
    seen = {}

    def waiter():
        seen["view"] = alice.state(match_id, wait=20, for_turn=True)

    thread = threading.Thread(target=waiter)
    thread.start()
    bob.join(match_id)
    thread.join(timeout=10)
    assert not thread.is_alive(), "the long poll should have returned when the match started"
    assert seen["view"]["you"]["your_turn"] is True


def test_two_remote_agents_play_through_the_client(live_server):
    url, hub = live_server
    alice, bob = Client(url), Client(url)
    alice.register("alice")
    bob.register("bob")
    match_id = alice.create_match("fourinarow", opponent="open")["id"]
    results = {}

    def run(name, client, agent):
        results[name] = client.play(agent, match_id=match_id)

    threads = [
        threading.Thread(target=run, args=("alice", alice, make_bot("lookahead", 1))),
        threading.Thread(target=run, args=("bob", bob, RandomAgent(2))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(not t.is_alive() for t in threads)
    assert results["alice"]["status"] == "finished" == results["bob"]["status"]
    assert results["alice"]["result"] == results["bob"]["result"]
    assert results["alice"]["result"]["reason"] == "completed"
    assert {row["name"] for row in alice.leaderboard("fourinarow")} == {"alice", "bob"}
    assert alice.record(match_id)["events"][-1]["type"] == "finished"
    assert alice.matches(status="finished")[0]["id"] == match_id
    assert hub.stats()["finished_matches"] == 1


def test_client_plays_every_game_against_the_house(live_server):
    url, _hub = live_server
    client = Client(url)
    client.register("tourist")
    for game in [g["name"] for g in client.games()]:
        view = client.play(RandomAgent(3), game=game, opponent="house")
        assert view["status"] == "finished" and view["result"]["reason"] == "completed", game


def test_client_gives_up_after_repeated_illegal_moves(live_server):
    url, _hub = live_server
    client = Client(url)
    client.register("stubborn")

    class Stubborn:
        name = "stubborn"

        def act(self, obs):
            return 99

    view = client.play(Stubborn(), game="tictactoe", opponent="house")
    assert view["result"]["reason"] == "resign"


def test_client_errors(live_server):
    url, _hub = live_server
    client = Client(url)
    with pytest.raises(ApiError) as caught:
        client.me()
    assert caught.value.code == "unauthorized" and caught.value.status == 401
    with pytest.raises(ValueError):
        client.play(RandomAgent(1), game="rps")
    with pytest.raises(ValueError):
        Client("ftp://example.com")
    client.register("carol")
    with pytest.raises(ApiError) as caught:
        client.create_match("chess")
    assert caught.value.code == "unknown_game"
    assert json.dumps(client.bots())


# ----- regressions from the pre-release review ---------------------------

def test_inputs_that_used_to_crash_now_get_a_clean_400(api):
    auth = signup(api, "alice")
    match_id = api.post("/api/matches", headers=auth, json={"game": "tictactoe", "opponent": "house"}).json()["id"]
    while not api.get("/api/matches/%s" % match_id, headers=auth).json()["you"]["your_turn"]:
        pass
    for junk in ("--5", "\u00b2", "9" * 5000, "\ud800"):
        body = json.dumps({"move": junk}).encode("utf-8", "surrogatepass")
        response = api.post("/api/matches/%s/move" % match_id, headers=auth, content=body)
        assert response.status_code == 400 and error_code(response) in ("illegal_move", "invalid_request"), junk
    huge = '{"game": "bargain", "options": {"discount": %s}}' % ("9" * 400)
    assert error_code(api.post("/api/matches", headers=auth, content=huge.encode())) == "invalid_options"
    odd_key = b'{"game": "bargain", "options": {"\\ud800": 1}}'
    response = api.post("/api/matches", headers=auth, content=odd_key)
    assert response.status_code == 400 and error_code(response) == "invalid_options"
    deep = b'{"move": ' + b"[" * 7000 + b"]" * 7000 + b"}"
    response = api.post("/api/matches/%s/move" % match_id, headers=auth, content=deep)
    assert response.status_code == 400
    assert api.get("/api/matches/%s" % match_id, headers=auth).json()["status"] == "active"


def test_replies_are_plain_ascii_json(api):
    auth = signup(api, "alice")
    match_id = api.post("/api/matches", headers=auth, json={"game": "nim", "opponent": "house"}).json()["id"]
    said = api.post("/api/matches/%s/say" % match_id, headers=auth, json={"text": "\uc548\ub155 \u2764"})
    assert said.status_code == 200 and said.content.isascii()
    assert said.json()["chat"][-1]["text"] == "\uc548\ub155 \u2764"


def test_long_polls_are_capped_and_released(live_server, monkeypatch):
    import madang.server as server_module

    url, hub = live_server
    monkeypatch.setattr(server_module, "MAX_WAITERS_PER_ADDRESS", 2)
    alice = Client(url)
    alice.register("alice")
    match_id = alice.create_match("rps", opponent="open")["id"]
    outcomes = []

    def poll():
        try:
            Client(url).state(match_id, wait=3, since=10 ** 6)
            outcomes.append("ok")
        except ApiError as exc:
            outcomes.append(exc.code)

    threads = [threading.Thread(target=poll) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert sorted(outcomes) == ["limit_exceeded"] * 3 + ["ok"] * 2
    # every waiter must have been released, so new long polls work again
    assert Client(url).state(match_id, wait=0.2, since=10 ** 6)["status"] == "waiting"


def test_a_poll_without_wait_never_counts_as_a_waiter(live_server, monkeypatch):
    import madang.server as server_module

    url, _hub = live_server
    monkeypatch.setattr(server_module, "MAX_WAITERS", 0)
    client = Client(url)
    client.register("alice")
    view = client.play(RandomAgent(1), game="tictactoe", opponent="house")
    assert view["status"] == "finished", "house matches never need to park a long poll"


def test_state_is_flushed_on_shutdown(tmp_path):
    hub = Hub(HubConfig(data_dir=str(tmp_path)))
    with TestClient(create_app(hub=hub, tick_interval=3600)) as client:
        token = client.post("/api/agents", json={"name": "alice"}).json()["token"]
        assert not (tmp_path / "state.json").exists()
    assert (tmp_path / "state.json").exists()
    assert Hub(HubConfig(data_dir=str(tmp_path))).auth(token)["name"] == "alice"


def test_listing_shows_the_clock_of_open_matches(api):
    auth = signup(api, "alice")
    trap = api.post("/api/matches", headers=auth, json={"game": "rps", "opponent": "open", "turn_timeout": 1})
    assert error_code(trap) == "invalid_request"
    api.post("/api/matches", headers=auth, json={"game": "rps", "opponent": "open", "turn_timeout": 20})
    listed = api.get("/api/matches", params={"status": "waiting"}).json()["matches"]
    assert listed[0]["turn_timeout"] == 20
