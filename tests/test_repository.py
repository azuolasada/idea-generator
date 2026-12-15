"""Repository functions against the real Postgres (`session` fixture: conftest.py).

Skipped when DATABASE_URL isn't set; `make test` loads it from .env.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from idea_generator.agents.evaluator import Criterion
from idea_generator.agents.generator import PreviousIdea
from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.db import repository as repo
from idea_generator.db.models import (
    AgentName,
    Challenge,
    CriterionScore,
    Evaluation,
    LLMCall,
    Project,
    Run,
    RunStatus,
)
from idea_generator.db.repository import CallRecord
from idea_generator.llm import Usage

pytestmark = pytest.mark.integration

CRITERIA = (Criterion("demand", "m", "lo", "hi"), Criterion("cost", "m", "lo", "hi"))
IDEAS = [
    {"idea_id": 1, "title": "A", "description": "a"},
    {"idea_id": 2, "title": "B", "description": "b"},
]


def evaluation(demand: int = 8, cost: int = 5, overall: int = 7) -> dict:
    """In the evaluator's output shape."""
    return {
        "idea_id": 1,
        "criteria": {
            "demand": {"reason": "people want it", "score": demand},
            "cost": {"reason": "cheap", "score": cost},
        },
        "overall": {"reason": "solid", "score": overall},
        "summary": "worth testing",
    }


def new_run(session: Session, name: str = "p") -> Run:
    project = repo.get_or_create_project(session, name)
    return repo.create_run(
        session, project, "Ideas please.", load_config(CONFIG_PATH), CRITERIA
    )


def run_with_ideas(session: Session) -> Run:
    run = new_run(session)
    repo.save_ideas(session, run, IDEAS)
    return run


def count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_get_or_create_project_reuses_existing(session):
    first = repo.get_or_create_project(session, "same")
    second = repo.get_or_create_project(session, "same")
    other = repo.get_or_create_project(session, "other")

    assert first.id == second.id
    assert other.id != first.id
    assert count(session, Project) == 2


def test_load_history_returns_all_runs_oldest_first(session):
    first = run_with_ideas(session)
    repo.save_evaluations(session, first, {1: evaluation(overall=7)}, {2: "boom"})
    # A failed run's ideas count too: they were generated
    repo.finish_run(session, first, RunStatus.FAILED, "boom")
    second = new_run(session)
    repo.save_ideas(session, second, [{"idea_id": 1, "title": "C", "description": "c"}])
    repo.save_evaluations(session, second, {1: evaluation(overall=3)}, {})

    assert repo.load_history(session, "p") == [
        PreviousIdea("A", score=7, reason="solid"),
        PreviousIdea("B"),  # never evaluated
        PreviousIdea("C", score=3, reason="solid"),
    ]


def test_load_history_ignores_other_projects(session):
    run_with_ideas(session)
    new_run(session, name="other")  # a run without ideas

    assert repo.load_history(session, "other") == []


def test_load_history_of_unknown_project_is_empty(session):
    assert repo.load_history(session, "nope") == []
    assert count(session, Project) == 0  # reading doesn't create the project


def test_create_run_stores_copies(session):
    run = new_run(session)
    session.expire_all()
    run = session.get_one(Run, run.id)

    assert run.status is RunStatus.RUNNING
    assert run.prompt == "Ideas please."
    assert run.finished_at is None
    config = load_config(CONFIG_PATH)
    assert run.config["agents"]["evaluator"]["model"] == config.agents.evaluator.model
    assert run.config["run"]["n_ideas"] == config.run.n_ideas
    assert run.criteria == [
        {"name": "demand", "meaning": "m", "low": "lo", "high": "hi"},
        {"name": "cost", "meaning": "m", "low": "lo", "high": "hi"},
    ]


def test_save_ideas_maps_idea_id_to_idea_no(session):
    run = run_with_ideas(session)
    session.expire_all()

    ideas = session.get_one(Run, run.id).ideas
    assert [(i.idea_no, i.title, i.description) for i in ideas] == [
        (1, "A", "a"),
        (2, "B", "b"),
    ]


def test_save_challenges_ranks_in_order_and_records_errors(session):
    run = run_with_ideas(session)
    repo.save_challenges(session, run, {1: ["worst", "minor"]}, {2: "boom"})
    session.expire_all()

    first, second = session.get_one(Run, run.id).ideas
    assert [(c.rank, c.text) for c in first.challenges] == [(1, "worst"), (2, "minor")]
    assert first.challenge_error is None
    assert second.challenges == []
    assert second.challenge_error == "boom"


def test_save_evaluations_stores_scores_and_records_errors(session):
    run = run_with_ideas(session)
    repo.save_evaluations(session, run, {1: evaluation()}, {2: "invalid score"})
    session.expire_all()

    first, second = session.get_one(Run, run.id).ideas
    assert first.evaluation is not None
    assert first.evaluation.overall_score == 7
    assert first.evaluation.overall_reason == "solid"
    assert first.evaluation.summary == "worth testing"
    assert {s.criterion: (s.score, s.reason) for s in first.evaluation.scores} == {
        "demand": (8, "people want it"),
        "cost": (5, "cheap"),
    }
    assert second.evaluation is None
    assert second.evaluation_error == "invalid score"
    assert count(session, Evaluation) == 1
    assert count(session, CriterionScore) == 2


@pytest.mark.parametrize(
    "save",
    [
        lambda s, run: repo.save_challenges(s, run, {99: ["x"]}, {}),
        lambda s, run: repo.save_challenges(s, run, {}, {99: "boom"}),
        lambda s, run: repo.save_evaluations(s, run, {99: evaluation()}, {}),
        lambda s, run: repo.save_llm_call(
            s, run, CallRecord(AgentName.EVALUATOR, "claude_sdk", True, idea_no=99)
        ),
    ],
    ids=["challenges", "challenge_errors", "evaluations", "llm_call"],
)
def test_unknown_idea_no_raises(session, save):
    run = run_with_ideas(session)
    with pytest.raises(ValueError, match="99"):
        save(session, run)
    assert count(session, Challenge) == 0


def test_save_llm_call_copies_usage(session):
    run = run_with_ideas(session)
    usage = Usage(
        provider="claude_sdk",
        model="claude-haiku-5-5",
        cost_usd=0.012345,
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=10,
        cache_write_tokens=20,
        duration_ms=1500,
        num_turns=1,
    )
    repo.save_llm_call(
        session,
        run,
        CallRecord(AgentName.EVALUATOR, "claude_sdk", True, idea_no=2, usage=usage),
    )
    session.expire_all()

    [call] = session.get_one(Run, run.id).llm_calls
    second_idea = session.get_one(Run, run.id).ideas[1]
    assert call.agent is AgentName.EVALUATOR
    assert call.idea_id == second_idea.id
    assert call.success and call.error is None
    assert (call.provider, call.model) == ("claude_sdk", "claude-haiku-5-5")
    assert call.cost_usd == pytest.approx(0.012345)
    assert (call.input_tokens, call.output_tokens) == (100, 50)
    assert (call.cache_read_tokens, call.cache_write_tokens) == (10, 20)
    assert (call.duration_ms, call.num_turns) == (1500, 1)


def test_save_llm_call_without_usage_or_idea(session):
    """A generator call that failed before the model ran: no idea, no cost."""
    run = new_run(session)
    repo.save_llm_call(
        session,
        run,
        CallRecord(AgentName.GENERATOR, "claude_sdk", False, error="CLI crashed"),
    )
    session.expire_all()

    [call] = session.get_one(Run, run.id).llm_calls
    assert call.idea_id is None
    assert not call.success
    assert call.error == "CLI crashed"
    assert call.provider == "claude_sdk"
    assert call.model is None and call.cost_usd is None and call.input_tokens is None


def test_cost_per_run_is_a_sum(session):
    run = run_with_ideas(session)
    other = new_run(session, name="other")
    for target, cost in [(run, 0.01), (run, 0.02), (run, None), (other, 0.5)]:
        usage = Usage(provider="claude_sdk", cost_usd=cost)
        repo.save_llm_call(
            session,
            target,
            CallRecord(AgentName.CHALLENGER, "claude_sdk", True, usage=usage),
        )

    totals = dict(
        session.execute(
            select(LLMCall.run_id, func.sum(LLMCall.cost_usd)).group_by(LLMCall.run_id)
        ).all()
    )
    assert totals[run.id] == pytest.approx(0.03)
    assert totals[other.id] == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("status", "error"),
    [(RunStatus.SUCCEEDED, None), (RunStatus.FAILED, "generator returned no ideas")],
)
def test_finish_run(session, status, error):
    run = new_run(session)
    repo.finish_run(session, run, status, error)
    session.expire_all()

    run = session.get_one(Run, run.id)
    assert run.status is status
    assert run.error == error
    assert run.finished_at is not None
    assert run.finished_at >= run.started_at
