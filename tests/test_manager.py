"""Pipeline orchestration, with the agents replaced by fakes."""

import asyncio

import pytest

from idea_generator import manager
from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.db.models import AgentName
from idea_generator.db.repository import CallRecord
from tests.conftest import FAKE_USAGE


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


def test_run_generator_numbers_ideas_and_records_call(monkeypatch, config):
    ideas = [{"title": "A", "description": "a"}, {"title": "B", "description": "b"}]
    response = {"success": True, "result": {"ideas": ideas}, "usage": FAKE_USAGE}
    monkeypatch.setattr(
        manager, "GeneratorAgent", fake_agent("generate", lambda **_: response)
    )

    result, call = asyncio.run(manager.run_generator("p", config))

    assert [i["idea_id"] for i in result] == [1, 2]
    assert result[1]["title"] == "B"
    assert call == CallRecord(
        agent=AgentName.GENERATOR,
        provider=config.agents.generator.provider,
        success=True,
        usage=FAKE_USAGE,
    )


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"success": False, "result": "boom", "usage": None}, "boom"),
        (
            {"success": True, "result": {"ideas": []}, "usage": FAKE_USAGE},
            "Generator returned no ideas",
        ),
    ],
    ids=["llm_error", "no_ideas"],
)
def test_run_generator_failure_carries_call(monkeypatch, config, response, error):
    monkeypatch.setattr(
        manager, "GeneratorAgent", fake_agent("generate", lambda **_: response)
    )
    with pytest.raises(manager.GenerationFailed, match=error) as exc:
        asyncio.run(manager.run_generator("p", config))

    # Still a ValueError, and the failed call is kept so its cost can be saved
    assert isinstance(exc.value, ValueError)
    assert not exc.value.call.success
    assert exc.value.call.error == error
    assert exc.value.call.usage == response["usage"]


IDEAS = [
    {"idea_id": 1, "title": "A", "description": "a"},
    {"idea_id": 2, "title": "B", "description": "b"},
]


def test_run_challenger_keeps_errors_and_calls(monkeypatch, config):
    def respond(idea_id, **_):
        if idea_id == 2:
            return {"success": False, "result": "error", "usage": None}
        return {
            "success": True,
            "result": {"idea_id": idea_id, "challenges": ["x"]},
            "usage": FAKE_USAGE,
        }

    monkeypatch.setattr(manager, "ChallengerAgent", fake_agent("challenge", respond))

    stage = asyncio.run(manager.run_challenger("p", IDEAS, config))

    assert stage.ok == {1: ["x"]}
    assert stage.errors == {2: "error"}
    assert [(c.agent, c.idea_no, c.success, c.error) for c in stage.calls] == [
        (AgentName.CHALLENGER, 1, True, None),
        (AgentName.CHALLENGER, 2, False, "error"),
    ]
    assert [c.usage for c in stage.calls] == [FAKE_USAGE, None]


def test_run_evaluator_skips_unchallenged_ideas(monkeypatch, config):
    evaluated = []

    def respond(idea_id, **_):
        evaluated.append(idea_id)
        return {"success": True, "result": {"idea_id": idea_id}, "usage": FAKE_USAGE}

    monkeypatch.setattr(manager, "EvaluatorAgent", fake_agent("evaluate", respond))

    stage = asyncio.run(
        manager.run_evaluator("p", IDEAS, {1: ["x"]}, criteria=(), config=config)
    )

    assert evaluated == [1]
    assert stage.ok == {1: {"idea_id": 1}}
    assert stage.errors == {}  # a skipped idea isn't an evaluation failure
    [call] = stage.calls
    assert (call.agent, call.idea_no, call.usage) == (
        AgentName.EVALUATOR,
        1,
        FAKE_USAGE,
    )


def test_run_evaluator_keeps_errors(monkeypatch, config):
    def respond(idea_id, **_):
        return {"success": False, "result": "invalid score", "usage": FAKE_USAGE}

    monkeypatch.setattr(manager, "EvaluatorAgent", fake_agent("evaluate", respond))

    stage = asyncio.run(
        manager.run_evaluator("p", IDEAS, {1: ["x"], 2: ["y"]}, (), config)
    )

    assert stage.ok == {}
    assert stage.errors == {1: "invalid score", 2: "invalid score"}
    # The calls failed but cost money: their usage is kept
    assert [c.usage for c in stage.calls] == [FAKE_USAGE, FAKE_USAGE]
