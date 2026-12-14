"""RunRecorder against the real Postgres (`session` fixture: conftest.py).

The recorder commits after each stage. Inside the test session a commit only
releases a savepoint, so everything is still rolled back after each test.
"""

import pytest
from sqlalchemy import func, select

from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.db.models import AgentName, LLMCall, Project, Run, RunStatus
from idea_generator.db.recorder import RunRecorder
from idea_generator.db.repository import CallRecord
from tests.conftest import FAKE_USAGE
from tests.test_repository import CRITERIA, IDEAS, evaluation

pytestmark = pytest.mark.integration


@pytest.fixture
def recorder(session) -> RunRecorder:
    return RunRecorder.start(
        session, "Ideas please.", load_config(CONFIG_PATH), CRITERIA
    )


def stored_run(recorder: RunRecorder) -> Run:
    """The run as stored, not as cached in the session."""
    recorder.session.expire_all()
    return recorder.session.get_one(Run, recorder.run.id)


def test_start_creates_running_run_in_config_project(recorder):
    run = stored_run(recorder)

    assert run.status is RunStatus.RUNNING
    assert run.prompt == "Ideas please."
    assert run.project.name == load_config(CONFIG_PATH).run.project


def test_start_reuses_project(session, recorder):
    again = RunRecorder.start(session, "Again.", load_config(CONFIG_PATH), CRITERIA)

    assert again.run.id != recorder.run.id
    assert again.run.project_id == recorder.run.project_id
    assert session.scalar(select(func.count()).select_from(Project)) == 1


def test_full_run_is_saved(recorder):
    recorder.ideas_done(IDEAS)
    recorder.challenges_done({1: ["too small"]}, {2: "boom"})
    recorder.evaluations_done({1: evaluation()}, {})
    recorder.calls_done(
        [
            CallRecord(AgentName.GENERATOR, "claude_sdk", True, usage=FAKE_USAGE),
            CallRecord(AgentName.CHALLENGER, "claude_sdk", True, idea_no=1),
            CallRecord(AgentName.CHALLENGER, "claude_sdk", False, 2, "boom"),
            CallRecord(AgentName.EVALUATOR, "claude_sdk", True, idea_no=1),
        ]
    )
    recorder.finish(RunStatus.SUCCEEDED)

    run = stored_run(recorder)
    first, second = run.ideas
    assert run.status is RunStatus.SUCCEEDED
    assert run.error is None and run.finished_at is not None
    assert [c.text for c in first.challenges] == ["too small"]
    assert first.evaluation is not None and first.evaluation.overall_score == 7
    assert second.challenge_error == "boom"
    assert second.evaluation is None and second.evaluation_error is None
    assert {(c.agent, c.idea_id, c.success) for c in run.llm_calls} == {
        (AgentName.GENERATOR, None, True),
        (AgentName.CHALLENGER, first.id, True),
        (AgentName.CHALLENGER, second.id, False),
        (AgentName.EVALUATOR, first.id, True),
    }
    assert len(run.llm_calls) == 4


def test_failed_stage_rolls_back_only_that_stage(recorder):
    recorder.ideas_done(IDEAS)

    # The first call is flushed before the second one fails
    with pytest.raises(ValueError, match="99"):
        recorder.calls_done(
            [
                CallRecord(AgentName.CHALLENGER, "claude_sdk", True, idea_no=1),
                CallRecord(AgentName.CHALLENGER, "claude_sdk", True, idea_no=99),
            ]
        )

    run = stored_run(recorder)
    assert len(run.ideas) == 2  # the earlier stage is kept
    assert run.llm_calls == []  # nothing from the failed stage
    count = select(func.count()).select_from(LLMCall)
    assert recorder.session.scalar(count) == 0


def test_run_can_finish_as_failed_after_a_failed_stage(recorder):
    with pytest.raises(ValueError, match="99"):
        recorder.challenges_done({99: ["x"]}, {})

    recorder.finish(RunStatus.FAILED, "could not save challenges")

    run = stored_run(recorder)
    assert run.status is RunStatus.FAILED
    assert run.error == "could not save challenges"
    assert run.finished_at is not None
