"""Generator and challenger: prompts sent to the client and parsing of its output."""

import asyncio

from idea_generator.agents.challenger import ChallengerAgent, make_challenges_model
from idea_generator.agents.generator import (
    GeneratorAgent,
    Ideas,
    PreviousIdea,
    build_prompt,
    format_history,
)
from idea_generator.llm import LLMError, Usage
from tests.conftest import FAKE_USAGE, FakeClient


def test_generator_returns_ideas():
    ideas = {"ideas": [{"title": "A", "description": "a"}]}
    client = FakeClient(ideas)

    response = asyncio.run(
        GeneratorAgent(client, "sys").generate("Ideas please.", n_ideas=3)
    )

    assert response == {"success": True, "result": ideas, "usage": FAKE_USAGE}
    [call] = client.calls
    assert call["system_prompt"] == "sys"
    assert call["prompt"] == "Ideas please. Generate 3."
    assert call["schema"] == Ideas.model_json_schema()


HISTORY = [PreviousIdea("Dog walking", score=7, reason="solid"), PreviousIdea("Soap")]


def test_format_history_shows_scores_when_evaluated():
    assert format_history(HISTORY) == (
        '<previous_ideas count="2">\n'
        '<idea score="7"><title>Dog walking</title><reason>solid</reason></idea>\n'
        "<idea><title>Soap</title></idea>\n"
        "</previous_ideas>"
    )


def test_empty_history_leaves_prompt_unchanged():
    assert build_prompt("Ideas please.", 3, []) == "Ideas please. Generate 3."


def test_generator_sends_history():
    client = FakeClient({"ideas": []})

    asyncio.run(
        GeneratorAgent(client, "sys").generate(
            "Ideas please.", n_ideas=3, history=HISTORY
        )
    )

    [call] = client.calls
    assert "<request>\nIdeas please.\n</request>" in call["prompt"]
    assert format_history(HISTORY) in call["prompt"]
    assert "Generate 3 new ideas" in call["prompt"]


def test_generator_fails_on_llm_error():
    usage = Usage(provider="fake", cost_usd=0.02)
    client = FakeClient(error=LLMError("boom", usage=usage))

    response = asyncio.run(
        GeneratorAgent(client, "sys").generate("Ideas please.", n_ideas=1)
    )

    assert response == {"success": False, "result": "boom", "usage": usage}


def test_challenges_model_requires_exact_count():
    schema = make_challenges_model(3).model_json_schema()
    assert schema["required"] == [
        "against_reason_1",
        "against_reason_2",
        "against_reason_3",
    ]


def challenge(client, idea, n_against=2):
    agent = ChallengerAgent(client, "sys")
    return asyncio.run(agent.challenge("p", idea_id=1, idea=idea, n_against=n_against))


def test_challenger_returns_reasons_in_order(idea):
    client = FakeClient({"against_reason_2": "second", "against_reason_1": "first"})

    response = challenge(client, idea)

    assert response["success"]
    assert response["result"] == {"idea_id": 1, "challenges": ["first", "second"]}
    assert response["usage"] == FAKE_USAGE
    [call] = client.calls
    assert call["schema"] == make_challenges_model(2).model_json_schema()
    assert idea["title"] in call["prompt"]


def test_challenger_fails_on_missing_field(idea):
    response = challenge(FakeClient({"against_reason_1": "first"}), idea)

    assert not response["success"]
    assert "against_reason_2" in response["result"]
    assert response["usage"] == FAKE_USAGE  # the call itself succeeded and cost money


def test_challenger_fails_on_llm_error(idea):
    response = challenge(FakeClient(error=LLMError("boom")), idea)

    assert response == {"success": False, "result": "boom", "usage": None}
