"""Pipeline orchestration, with the agents replaced by fakes."""

import asyncio

import pytest

from idea_generator import manager
from idea_generator.config import CONFIG_PATH, load_config


@pytest.fixture
def config():
    return load_config(CONFIG_PATH)


def fake_agent(method: str, respond):
    """An agent class whose `method` returns `respond(**kwargs)`."""

    class Fake:
        def __init__(self, **_):
            pass

    async def call(self, **kwargs):
        return respond(**kwargs)

    setattr(Fake, method, call)
    return Fake


def test_run_generator_numbers_ideas(monkeypatch, config):
    ideas = [{"title": "A", "description": "a"}, {"title": "B", "description": "b"}]
    monkeypatch.setattr(
        manager,
        "GeneratorAgent",
        fake_agent(
            "generate", lambda **_: {"success": True, "result": {"ideas": ideas}}
        ),
    )

    result = asyncio.run(manager.run_generator("p", config))

    assert [i["idea_id"] for i in result] == [1, 2]
    assert result[1]["title"] == "B"


@pytest.mark.parametrize(
    "response",
    [
        {"success": False, "result": "boom"},
        {"success": True, "result": {"ideas": []}},
    ],
)
def test_run_generator_raises_when_nothing_generated(monkeypatch, config, response):
    monkeypatch.setattr(
        manager, "GeneratorAgent", fake_agent("generate", lambda **_: response)
    )
    with pytest.raises(ValueError):
        asyncio.run(manager.run_generator("p", config))


IDEAS = [
    {"idea_id": 1, "title": "A", "description": "a"},
    {"idea_id": 2, "title": "B", "description": "b"},
]


def test_run_challenger_maps_failures_to_none(monkeypatch, config):
    def respond(idea_id, **_):
        if idea_id == 2:
            return {"success": False, "result": "error"}
        return {"success": True, "result": {"idea_id": idea_id, "challenges": ["x"]}}

    monkeypatch.setattr(manager, "ChallengerAgent", fake_agent("challenge", respond))

    result = asyncio.run(manager.run_challenger("p", IDEAS, config))

    assert result == {1: ["x"], 2: None}


def test_run_evaluator_skips_unchallenged_ideas(monkeypatch, config):
    evaluated = []

    def respond(idea_id, **_):
        evaluated.append(idea_id)
        return {"success": True, "result": {"idea_id": idea_id}}

    monkeypatch.setattr(manager, "EvaluatorAgent", fake_agent("evaluate", respond))

    result = asyncio.run(
        manager.run_evaluator(
            "p", IDEAS, {1: ["x"], 2: None}, criteria=(), config=config
        )
    )

    assert evaluated == [1]
    assert result == {1: {"idea_id": 1}, 2: None}
