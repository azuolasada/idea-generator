"""Generator and challenger: prompts sent to the client and parsing of its output."""

import asyncio

from idea_generator.agents.challenger import ChallengerAgent, make_challenges_model
from idea_generator.agents.generator import GeneratorAgent, Ideas
from idea_generator.llm import LLMError
from tests.conftest import FakeClient


def test_generator_returns_ideas():
    ideas = {"ideas": [{"title": "A", "description": "a"}]}
    client = FakeClient(ideas)

    response = asyncio.run(
        GeneratorAgent(client, "sys").generate("Ideas please.", n_ideas=3)
    )

    assert response == {"success": True, "result": ideas}
    [call] = client.calls
    assert call["system_prompt"] == "sys"
    assert call["prompt"] == "Ideas please. Generate 3."
    assert call["schema"] == Ideas.model_json_schema()


def test_generator_fails_on_llm_error():
    client = FakeClient(error=LLMError("boom"))

    response = asyncio.run(
        GeneratorAgent(client, "sys").generate("Ideas please.", n_ideas=1)
    )

    assert response == {"success": False, "result": "boom"}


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
    [call] = client.calls
    assert call["schema"] == make_challenges_model(2).model_json_schema()
    assert idea["title"] in call["prompt"]


def test_challenger_fails_on_missing_field(idea):
    response = challenge(FakeClient({"against_reason_1": "first"}), idea)

    assert not response["success"]
    assert "against_reason_2" in response["result"]


def test_challenger_fails_on_llm_error(idea):
    response = challenge(FakeClient(error=LLMError("boom")), idea)

    assert response == {"success": False, "result": "boom"}
