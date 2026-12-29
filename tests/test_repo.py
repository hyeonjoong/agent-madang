"""Repository hygiene: examples run, and text stays plain."""

import os
import pathlib
import runpy
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Typographic characters this project does not use anywhere: dashes, arrows, bullets,
# curly quotes, ellipsis, middle dot, section sign, typographic minus.
BANNED = {0x2014, 0x2013, 0x2022, 0x2026, 0x00B7, 0x00A7, 0x2212, 0x201C, 0x201D, 0x2018, 0x2019}
BANNED_RANGES = [(0x2190, 0x21FF), (0x2460, 0x24FF), (0x1F000, 0x1FAFF), (0x2600, 0x27BF)]


def text_files():
    skip = {".venv", ".git", "build", "dist", "__pycache__", ".pytest_cache", "data"}
    for path in ROOT.rglob("*"):
        if path.is_file() and not (set(path.relative_to(ROOT).parts) & skip) and "egg-info" not in str(path):
            if path.suffix in {".py", ".md", ".toml", ".yml", ".sh", ".txt", ".html", ""} or path.name == "Dockerfile":
                yield path


def test_no_typographic_characters():
    problems = []
    for path in text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for char in line:
                code = ord(char)
                if code in BANNED or any(low <= code <= high for low, high in BANNED_RANGES):
                    problems.append("%s:%d U+%04X" % (path.relative_to(ROOT), number, code))
        if path.suffix == ".md" and "**" in text:
            problems.append("%s uses double-asterisk bold" % path.relative_to(ROOT))
    assert not problems, problems


def test_python_sources_are_ascii():
    for path in (ROOT / "src").rglob("*.py"):
        path.read_text(encoding="ascii")


def test_custom_game_example_satisfies_the_contract():
    from madang.games import _REGISTRY
    from tests.test_games import playout

    module = runpy.run_path(str(ROOT / "examples" / "custom_game.py"))
    game = module["HighCard"]()
    _REGISTRY[game.name] = game
    try:
        for seed in range(30):
            state = playout(game.name, seed)
            assert game.observe(state, 0)["hands"] == state["hands"]
        fresh = game.new_state({}, __import__("random").Random(1))
        assert game.observe(fresh, 0)["hands"][1] is None and game.observe(fresh, None)["hands"] == [None, None]
    finally:
        _REGISTRY.pop(game.name, None)


@pytest.mark.parametrize("script", ["my_agent.py", "custom_game.py"])
def test_examples_run(script):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    done = subprocess.run([sys.executable, str(ROOT / "examples" / script)], capture_output=True,
                          text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "result:" in done.stdout


def demo_driver():
    """The Python block embedded in the static demo page, loaded as it is in the browser."""
    import json
    import re

    page = (ROOT / "space" / "demo" / "index.html").read_text(encoding="ascii")
    source = re.search(r'<script type="text/x-python" id="driver">(.*?)</script>', page, re.S).group(1)
    namespace = {}
    exec(compile(source, "demo-driver", "exec"), namespace)
    return namespace, json


def test_demo_page_driver_plays_every_game():
    from madang import game_names

    driver, json = demo_driver()
    catalogue = json.loads(driver["catalogue"]())
    assert [entry["name"] for entry in catalogue] == game_names()
    for entry in catalogue:
        for second in entry["bots"]:
            shown = json.loads(driver["watch"](entry["name"], entry["house"], second, 3))
            assert shown["result"]["reason"] == "completed"
            assert len(shown["frames"]) >= 2
            assert shown == json.loads(driver["watch"](entry["name"], entry["house"], second, 3))
        table = json.loads(driver["league"](entry["name"], 1, 1))["table"]
        assert sorted(row["name"] for row in table) == sorted(entry["bots"])


def test_demo_page_seat_refuses_bad_moves_and_finishes():
    from madang import game_names, house_bot_name

    driver, json = demo_driver()
    for name in game_names():
        view = json.loads(driver["sit"](name, house_bot_name(name)))
        assert view["error"] is None and view["obs"]["status"] == "active"
        for bad in ('"zzz"', "{", "", "99999999999999999999", "[1, 2", "null"):
            refused = json.loads(driver["sit_move"](bad))
            assert refused["error"], (name, bad)
            assert refused["obs"]["status"] == "active"
        for _ in range(300):
            obs = view["obs"]
            if obs["status"] != "active":
                break
            legal = obs.get("legal_moves") or []
            move = json.dumps(legal[0]) if legal else "0123"
            view = json.loads(driver["sit_move"](move))
            assert view["error"] is None, (name, move, view["error"])
        assert view["obs"]["status"] == "finished", name
        if name == "codebreak":
            assert "secret" in json.dumps(view["obs"])


def test_demo_code_guess_keeps_leading_zero():
    driver, json = demo_driver()
    driver["sit"]("codebreak", "random")
    view = json.loads(driver["sit_move"]("0123"))
    assert view["error"] is None
    mine = view["obs"]["seat"]
    assert "0123" in json.dumps(view["obs"])
    assert mine in (0, 1)
