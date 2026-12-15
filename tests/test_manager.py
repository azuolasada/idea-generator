"""Pipeline orchestration, with the agents replaced by fakes."""

import asyncio

import pytest

from idea_generator import manager
from idea_generator.agents.generator import PreviousIdea
from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.db.models import AgentName, RunStatus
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


class FakeRecorder:
    """A StageRecorder that remembers what it was asked to save, in order."""

    def __init__(self):
        self.saved: list[tuple] = []

    def ideas_done(self, ideas):
        self.saved.append(("ideas", [i["idea_id"] for i in ideas]))

    def challenges_done(self, challenges, errors):
        self.saved.append(("challenges", challenges, errors))

    def evaluations_done(self, evaluations, errors):
        self.saved.append(("evaluations", sorted(evaluations), errors))

    def calls_done(self, calls):
        self.saved.append(("calls", [(c.agent, c.idea_no) for c in calls]))

    def finish(self, status, error=None):
        self.saved.append(("finish", status, error))


EVALUATION = {
    "idea_id": 1,
    "criteria": {"demand": {"reason": "r", "score": 8}},
    "overall": {"reason": "r", "score": 7},
    "summary": "s",
}


def install_pipeline(monkeypatch, evaluate=None):
    """Fake agents: 2 ideas, idea 2's challenge fails, idea 1 is evaluated."""
    ideas = [{"title": "A", "description": "a"}, {"title": "B", "description": "b"}]

    def generate(**_):
        return {"success": True, "result": {"ideas": ideas}, "usage": FAKE_USAGE}

    def challenge(idea_id, **_):
        if idea_id == 2:
            return {"success": False, "result": "boom", "usage": FAKE_USAGE}
        return {
            "success": True,
            "result": {"idea_id": idea_id, "challenges": ["x"]},
            "usage": FAKE_USAGE,
        }

    def default_evaluate(**_):
        return {"success": True, "result": EVALUATION, "usage": FAKE_USAGE}

    monkeypatch.setattr(manager, "GeneratorAgent", fake_agent("generate", generate))
    monkeypatch.setattr(manager, "ChallengerAgent", fake_agent("challenge", challenge))
    monkeypatch.setattr(
        manager, "EvaluatorAgent", fake_agent("evaluate", evaluate or default_evaluate)
    )


def test_start_generation_saves_each_stage_and_succeeds(monkeypatch, config):
    install_pipeline(monkeypatch)
    recorder = FakeRecorder()

    asyncio.run(manager.start_generation("p", config, (), recorder))

    assert recorder.saved == [
        ("ideas", [1, 2]),
        ("calls", [(AgentName.GENERATOR, None)]),
        ("challenges", {1: ["x"]}, {2: "boom"}),
        ("calls", [(AgentName.CHALLENGER, 1), (AgentName.CHALLENGER, 2)]),
        ("evaluations", [1], {}),
        ("calls", [(AgentName.EVALUATOR, 1)]),
        ("finish", RunStatus.SUCCEEDED, None),
    ]


def test_start_generation_passes_history_to_generator(monkeypatch, config):
    install_pipeline(monkeypatch)
    seen = []

    def generate(history, **_):
        seen.append(history)
        ideas = [{"title": "A", "description": "a"}]
        return {"success": True, "result": {"ideas": ideas}, "usage": FAKE_USAGE}

    monkeypatch.setattr(manager, "GeneratorAgent", fake_agent("generate", generate))
    history = [PreviousIdea("Old", score=7, reason="solid")]

    asyncio.run(manager.start_generation("p", config, (), FakeRecorder(), history))

    assert seen == [history]


def test_failed_generation_saves_its_call_and_fails_the_run(monkeypatch, config):
    response = {"success": False, "result": "boom", "usage": FAKE_USAGE}
    monkeypatch.setattr(
        manager, "GeneratorAgent", fake_agent("generate", lambda **_: response)
    )
    recorder = FakeRecorder()

    with pytest.raises(manager.GenerationFailed):
        asyncio.run(manager.start_generation("p", config, (), recorder))

    assert recorder.saved == [
        ("calls", [(AgentName.GENERATOR, None)]),
        ("finish", RunStatus.FAILED, "GenerationFailed: boom"),
    ]


def test_crash_mid_run_keeps_earlier_stages_and_fails_the_run(monkeypatch, config):
    def evaluate(**_):
        raise RuntimeError("evaluator crashed")

    install_pipeline(monkeypatch, evaluate=evaluate)
    recorder = FakeRecorder()

    with pytest.raises(RuntimeError, match="evaluator crashed"):
        asyncio.run(manager.start_generation("p", config, (), recorder))

    assert [s[0] for s in recorder.saved] == [
        "ideas",
        "calls",
        "challenges",
        "calls",
        "finish",
    ]
    assert recorder.saved[-1] == (
        "finish",
        RunStatus.FAILED,
        "RuntimeError: evaluator crashed",
    )


def test_failure_to_record_failure_keeps_original_error(monkeypatch, config):
    """If the DB is gone too, the caller still sees why the run failed."""
    response = {"success": False, "result": "boom", "usage": None}
    monkeypatch.setattr(
        manager, "GeneratorAgent", fake_agent("generate", lambda **_: response)
    )

    class BrokenRecorder(FakeRecorder):
        def finish(self, status, error=None):
            raise ConnectionError("db gone")

    with pytest.raises(manager.GenerationFailed, match="boom"):
        asyncio.run(manager.start_generation("p", config, (), BrokenRecorder()))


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
