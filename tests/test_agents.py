"""Generator and challenger: parsing of the agent's structured output."""

import asyncio

from idea_generator.agents.challenger import ChallengerAgent, make_challenges_model
from idea_generator.agents.generator import GeneratorAgent
from tests.conftest import make_result


def test_generator_returns_ideas(fake_query):
    ideas = {"ideas": [{"title": "A", "description": "a"}]}
    fake_query("idea_generator.agents.generator", make_result(ideas))

    response = asyncio.run(GeneratorAgent("sys").generate("Ideas please.", n_ideas=1))

    assert response == {"success": True, "result": ideas}


def test_generator_fails_without_result(fake_query):
    fake_query("idea_generator.agents.generator")  # stream ends with no ResultMessage

    response = asyncio.run(GeneratorAgent("sys").generate("Ideas please.", n_ideas=1))

    assert not response["success"]


def test_challenges_model_requires_exact_count():
    schema = make_challenges_model(3).model_json_schema()
    assert schema["required"] == [
        "against_reason_1",
        "against_reason_2",
        "against_reason_3",
    ]


def test_challenger_returns_reasons_in_order(fake_query, idea):
    output = {"against_reason_2": "second", "against_reason_1": "first"}
    fake_query("idea_generator.agents.challenger", make_result(output))

    response = asyncio.run(
        ChallengerAgent("sys").challenge("p", idea_id=1, idea=idea, n_against=2)
    )

    assert response["success"]
    assert response["result"] == {"idea_id": 1, "challenges": ["first", "second"]}
