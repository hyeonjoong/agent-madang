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
            if path.suffix in {".py", ".md", ".toml", ".yml", ".sh", ".txt", ""} or path.name == "Dockerfile":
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
