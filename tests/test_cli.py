"""The command line."""

import json

import pytest

from madang.cli import main


def test_games_and_bots(capsys):
    assert main(["games", "-v"]) == 0
    out = capsys.readouterr().out
    assert "tictactoe" in out and "rules:" in out and "house:" in out
    assert main(["bots"]) == 0
    assert "tit_for_tat" in capsys.readouterr().out


def test_play_prints_a_result(capsys):
    assert main(["play", "tictactoe", "minimax", "random", "--seed", "3"]) == 0
    out = capsys.readouterr().out
    assert "Winner:" in out and "seed: 3" in out
    assert main(["play", "nim", "nim_optimal", "random", "--seed", "1", "--json",
                 "--options", '{"piles": [1, 2]}']) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["game"] == "nim" and record["options"] == {"piles": [1, 2]}


def test_tournament(capsys):
    assert main(["tournament", "dilemma", "--rounds", "1"]) == 0
    out = capsys.readouterr().out
    assert "always_defect" in out and "rating" in out


def test_friendly_errors(capsys):
    assert main([]) == 2
    with pytest.raises(SystemExit):
        main(["play", "tictactoe", "nim_optimal", "random"])
    with pytest.raises(SystemExit):
        main(["play", "tictactoe", "minimax", "nobody"])
    with pytest.raises(SystemExit):
        main(["play", "rps", "random", "random", "--options", "not json"])
    with pytest.raises(SystemExit):
        main(["tournament", "rps", "random"])
    assert main(["play", "chess", "random", "random"]) == 1
    assert "unknown game" in capsys.readouterr().err
    assert main(["play", "rps", "random", "random", "--options", '{"rounds": 99}']) == 1


def test_join_plays_on_a_server(live_server, capsys):
    url, hub = live_server
    assert main(["join", url, "--game", "codebreak", "--name", "cli-tester", "--matches", "2"]) == 0
    captured = capsys.readouterr()
    assert captured.out.count("match ") == 2 and "registered as cli-tester" in captured.err
    assert hub.stats()["finished_matches"] == 2
