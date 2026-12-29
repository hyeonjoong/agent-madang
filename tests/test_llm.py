"""The language-model adapter, driven by fake completion functions."""

import types

import pytest

from madang import RandomAgent, Reply, play_match
from madang.llm import LLMAgent, build_prompt, claude_complete, extract_json_object
from madang.match import Match


def observation(game="tictactoe"):
    match = Match(game, seed=1)
    match.join("a", "alice")
    match.join("b", "bob")
    return match.observation(0)


def test_prompt_contains_what_a_model_needs():
    system, user = build_prompt(observation())
    assert "Tic-Tac-Toe" in system and "JSON object" in system and "0 to 8" in system
    assert "seat 0" in user and "bob" in user and "Legal moves" in user and "[0, 1, 2" in user
    _, long_user = build_prompt(observation("codebreak"))
    assert "5040 legal moves" in long_user


def test_extract_json_object():
    assert extract_json_object('{"move": 4}') == {"move": 4}
    assert extract_json_object('Sure! {"note": 1} then ```json\n{"move": "rock", "say": "hi"}\n```') == {
        "move": "rock", "say": "hi"}
    assert extract_json_object('I pick {"move": {"pile": 0, "take": 2}}.')["move"] == {"pile": 0, "take": 2}
    for bad in ("no json here", '{"moves": 1}', "{broken", "", None):
        with pytest.raises(ValueError):
            extract_json_object(bad)


def test_good_reply_is_used():
    agent = LLMAgent(lambda system, user: 'I will take the centre. {"move": 4, "say": "centre"}')
    reply = agent.act(observation())
    assert isinstance(reply, Reply) and reply.move == 4 and reply.say == "centre"
    assert agent.fallbacks == 0


def test_illegal_reply_is_retried_with_the_error():
    prompts = []

    def complete(system, user):
        prompts.append(user)
        return '{"move": 99}' if len(prompts) == 1 else '{"move": "3"}'

    agent = LLMAgent(complete)
    reply = agent.act(observation())
    assert reply.move == 3 and reply.say is None
    assert len(prompts) == 2 and "could not be used" in prompts[1] and "not legal" in prompts[1]
    assert agent.fallbacks == 0 and len(agent.errors) == 1


def test_garbage_falls_back_to_a_legal_move():
    calls = []
    agent = LLMAgent(lambda system, user: calls.append(1) or "I refuse to answer in JSON", max_retries=2, seed=1)
    move = agent.act(observation())
    assert move in range(9) and len(calls) == 3 and agent.fallbacks == 1


def test_a_failing_model_call_falls_back_without_retry_storm():
    calls = []

    def complete(system, user):
        calls.append(1)
        raise ConnectionError("network down")

    agent = LLMAgent(complete, seed=1)
    assert agent.act(observation()) in range(9)
    assert len(calls) == 1 and agent.fallbacks == 1 and "network down" in agent.errors[0]


def test_llm_agent_completes_whole_matches():
    def scripted(system, user):
        return '{"move": "cooperate", "say": "let us both do well"}'

    match = play_match("dilemma", [LLMAgent(scripted, name="model"), RandomAgent(1)], seed=1)
    assert match.result["reason"] == "completed"
    assert match.chat()[0]["text"] == "let us both do well"
    rambler = LLMAgent(lambda system, user: "hmm", name="rambler", seed=2)
    for game in ("tictactoe", "nim", "fourinarow", "bargain", "codebreak", "rps"):
        match = play_match(game, [rambler, RandomAgent(3)], seed=4)
        assert match.result["reason"] == "completed", game


def test_overlong_say_is_trimmed():
    agent = LLMAgent(lambda system, user: '{"move": 0, "say": "%s"}' % ("x" * 500))
    assert len(agent.act(observation()).say) == 280


def test_claude_complete_builds_the_request():
    seen = {}

    class FakeMessages:
        def create(self, **kwargs):
            seen.update(kwargs)
            blocks = [types.SimpleNamespace(type="thinking", thinking=""),
                      types.SimpleNamespace(type="text", text='{"move": 4}')]
            return types.SimpleNamespace(stop_reason=seen.get("_stop", "end_turn"), content=blocks)

    fake = types.SimpleNamespace(beta=types.SimpleNamespace(messages=FakeMessages()))
    pytest.importorskip("anthropic")
    complete = claude_complete(client=fake)
    assert complete("sys", "user") == '{"move": 4}'
    assert seen["model"] == "claude-opus-5-6" and seen["system"] == "sys"
    assert seen["messages"] == [{"role": "user", "content": "user"}]
    assert seen["output_config"] == {"effort": "low"} and seen["fallbacks"] == "default"
    assert "thinking" not in seen and "temperature" not in seen
    seen["_stop"] = "refusal"
    agent = LLMAgent(complete, seed=1)
    assert agent.act(observation()) in range(9) and agent.fallbacks == 1
