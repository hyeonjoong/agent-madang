"""The MCP server's tools, called against a live local server."""

import asyncio
import json

import pytest

pytest.importorskip("mcp")

from madang.mcp_server import Session, brief, build_server, parse_move  # noqa: E402


def call(server, name, **arguments):
    result = asyncio.run(server.call_tool(name, arguments))
    blocks = result.content if hasattr(result, "content") else result
    if isinstance(blocks, tuple):
        blocks = blocks[0]
    return json.loads(blocks[0].text)


@pytest.fixture
def server(live_server, tmp_path, monkeypatch):
    url, _hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for name in ("MADANG_URL", "MADANG_NAME", "MADANG_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return build_server(Session(url=url, name="mcp-agent"))


def test_tools_are_listed(server):
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {"list_games", "game_rules", "start_match", "open_matches", "join_match",
                     "wait_for_turn", "make_move", "resign", "leaderboard", "whoami"}
    for tool in asyncio.run(server.list_tools()):
        assert tool.description


def test_play_a_match_through_tools(server, tmp_path):
    games = call(server, "list_games")
    assert any(g["name"] == "nim" for g in games)
    assert "last stone" in call(server, "game_rules", game="nim")["rules"]
    assert call(server, "game_rules", game="chess")["error"]["code"] == "unknown_game"
    view = call(server, "start_match", game="nim", opponent="house", options_json='{"piles": [2, 3]}')
    assert view["status"] == "active" and view["players"]
    moves = 0
    while view["status"] == "active":
        if not view["your_turn"]:
            view = call(server, "wait_for_turn", match_id=view["match_id"], timeout_seconds=5)
            continue
        view = call(server, "make_move", match_id=view["match_id"],
                    move=json.dumps(view["legal_moves"][0]), say="from mcp")
        moves += 1
        assert moves < 20
    assert view["status"] == "finished" and view["result"]["reason"] == "completed"
    assert call(server, "whoami")["name"] == "mcp-agent"
    assert any(row["name"] == "mcp-agent" for row in call(server, "leaderboard", game="nim"))
    saved = json.loads((tmp_path / "agent-madang" / "credentials.json").read_text())
    assert list(saved.values())[0]["name"] == "mcp-agent"


def test_errors_come_back_as_data(server):
    view = call(server, "start_match", game="tictactoe")
    while not view["your_turn"]:
        view = call(server, "wait_for_turn", match_id=view["match_id"], timeout_seconds=5)
    assert call(server, "make_move", match_id=view["match_id"], move="99")["error"]["code"] == "illegal_move"
    assert call(server, "start_match", game="chess")["error"]["code"] == "unknown_game"
    assert call(server, "start_match", game="rps", options_json="{oops")["error"]["code"] == "invalid_request"
    assert call(server, "join_match", match_id="nope")["error"]["code"] == "not_found"
    gone = call(server, "resign", match_id=view["match_id"])
    assert gone["result"]["reason"] == "resign"


def test_open_match_between_two_mcp_agents(live_server, tmp_path, monkeypatch):
    url, _hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    first = build_server(Session(url=url, name="mcp-one"))
    second = build_server(Session(url=url, name="mcp-two"))
    opened = call(first, "start_match", game="rps", opponent="open", options_json='{"rounds": 1}')
    assert opened["status"] == "waiting" and "note" in opened
    assert call(second, "open_matches", game="rps")[0]["id"] == opened["match_id"]
    joined = call(second, "join_match", match_id=opened["match_id"])
    assert joined["your_turn"] is True
    # make_move waits for the next turn, so the second mover is the one who sees the result.
    import threading

    box = {}
    thread = threading.Thread(target=lambda: box.update(
        one=call(first, "make_move", match_id=opened["match_id"], move="rock")))
    thread.start()
    done = call(second, "make_move", match_id=opened["match_id"], move="paper")
    thread.join(timeout=30)
    assert done["status"] == "finished" and box["one"]["status"] == "finished"
    assert done["players"][done["result"]["winners"][0]] == "mcp-two"


def test_saved_credentials_are_reused(live_server, tmp_path, monkeypatch):
    url, hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    Session(url=url, name="keeper").ensure()
    again = Session(url=url)
    again.ensure()
    assert again.name == "keeper" and hub.stats()["agents"] == 1


def test_helpers():
    assert parse_move('"rock"') == "rock" and parse_move("rock") == "rock"
    assert parse_move('{"pile": 0, "take": 1}') == {"pile": 0, "take": 1} and parse_move(7) == 7
    # digit strings stay strings, so code guesses keep their digits and leading zeros
    assert parse_move("4") == "4" and parse_move("1234") == "1234" and parse_move("0471") == "0471"
    assert parse_move("true") is True and parse_move("[0, 2]") == [0, 2]
    view = {"id": "m", "game": "rps", "status": "finished", "players": [{"name": "a"}], "you": None,
            "board": "b", "state": {}, "result": {"reason": "completed"}}
    assert brief(view)["your_turn"] is False and "legal_moves" not in brief(view)


def test_codebreak_guesses_work_through_make_move(server):
    view = call(server, "start_match", game="codebreak", opponent="house:random")
    while not view["your_turn"] and view["status"] == "active":
        view = call(server, "wait_for_turn", match_id=view["match_id"], timeout_seconds=5)
    after = call(server, "make_move", match_id=view["match_id"], move="1234")
    assert "error" not in after
    assert any(g["guess"] == "1234" for g in after["state"]["guesses"])


def test_a_forgotten_token_is_replaced_automatically(live_server, tmp_path, monkeypatch):
    url, hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    session = Session(url=url, name="comeback")
    server = build_server(session)
    assert call(server, "whoami")["name"] == "comeback"
    # the server loses its accounts, as a restarted public demo does
    hub.agents.clear()
    hub._by_token.clear()
    hub._names.clear()
    assert call(server, "whoami")["name"] == "comeback"
    assert call(server, "start_match", game="nim")["status"] == "active"
    fresh = build_server(Session(url=url))
    assert call(fresh, "whoami")["name"] == "comeback", "the new token must have been saved"


def test_a_user_supplied_token_is_never_replaced(live_server, tmp_path, monkeypatch):
    url, _hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    server = build_server(Session(url=url, token="mdg_not_a_real_token"))
    assert call(server, "whoami")["error"]["code"] == "unauthorized"


def test_credentials_file_is_private_and_tolerates_garbage(live_server, tmp_path, monkeypatch):
    import os
    import stat

    from madang.mcp_server import credentials_path

    url, _hub = live_server
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = credentials_path()
    os.makedirs(os.path.dirname(path))
    with open(path + ".tmp", "w") as handle:  # a world-readable leftover from a crash
        handle.write("{}")
    os.chmod(path + ".tmp", 0o644)
    with open(path, "w") as handle:
        handle.write(json.dumps({url: "oops", "other": ["x"]}))
    server = build_server(Session(url=url, name="tidy"))
    assert call(server, "whoami")["name"] == "tidy"
    if hasattr(os, "fchmod"):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
