"""Models against the real Postgres, inside a throwaway schema.

Needs the compose `db` service running and DATABASE_URL set:
    uv run --env-file .env pytest tests/test_db_models.py
Skipped when DATABASE_URL isn't set.
"""

import os
import uuid

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from idea_generator.config import DATABASE_URL_ENV
from idea_generator.db.models import (
    AgentName,
    Base,
    Challenge,
    CriterionScore,
    Evaluation,
    Idea,
    LLMCall,
    Project,
    Run,
    RunStatus,
)
from idea_generator.db.session import create_tables


@pytest.fixture(scope="module")
def engine():
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        pytest.skip(f"{DATABASE_URL_ENV} not set (run with `uv run --env-file .env`)")

    schema = f"test_{uuid.uuid4().hex[:8]}"
    eng = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    with eng.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        create_tables(eng)
        yield eng
    finally:
        with eng.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        eng.dispose()


@pytest.fixture
def session(engine):
    """A session whose changes are rolled back after each test."""
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        tx.rollback()


def make_run(session: Session, name: str = "p") -> Run:
    run = Run(
        project=Project(name=name),
        prompt="Ideas for brothers in Lithuania.",
        config={"run": {"n_ideas": 1}},
        criteria=[{"name": "demand", "meaning": "m", "low": "l", "high": "h"}],
    )
    session.add(run)
    session.flush()
    return run


def make_idea(run: Run, idea_no: int = 1) -> Idea:
    idea = Idea(idea_no=idea_no, title="Dog walking", description="Walk dogs.")
    run.ideas.append(idea)
    return idea


def test_all_tables_created(engine):
    assert set(inspect(engine).get_table_names()) == set(Base.metadata.tables)


def test_create_tables_is_repeatable(engine):
    create_tables(engine)  # tables already exist: nothing changes, no error


def test_full_run_round_trip(session):
    run = make_run(session)
    idea = make_idea(run)
    idea.challenges = [
        Challenge(rank=2, text="second"),
        Challenge(rank=1, text="first"),
    ]
    idea.evaluation = Evaluation(
        overall_score=7,
        overall_reason="r",
        summary="s",
        scores=[CriterionScore(criterion="demand", score=8, reason="r")],
    )
    session.flush()  # gives the idea its id
    run.llm_calls = [
        LLMCall(agent=AgentName.GENERATOR, provider="claude_sdk", success=True),
        LLMCall(
            agent=AgentName.EVALUATOR,
            idea_id=idea.id,
            provider="claude_sdk",
            model="claude-haiku-5-5",
            success=True,
            cost_usd=0.012345,
            input_tokens=100,
            output_tokens=50,
        ),
    ]
    session.flush()
    session.expire_all()

    loaded = session.get_one(Run, run.id)
    assert loaded.status is RunStatus.RUNNING
    assert loaded.started_at.tzinfo is not None
    assert loaded.config == {"run": {"n_ideas": 1}}
    [loaded_idea] = loaded.ideas
    assert [c.text for c in loaded_idea.challenges] == ["first", "second"]
    assert loaded_idea.evaluation is not None
    assert loaded_idea.evaluation.scores[0].score == 8

    calls = {c.agent: c for c in loaded.llm_calls}
    assert calls[AgentName.GENERATOR].idea_id is None
    assert calls[AgentName.EVALUATOR].idea_id == idea.id
    assert calls[AgentName.EVALUATOR].cost_usd == pytest.approx(0.012345)
    assert isinstance(calls[AgentName.EVALUATOR].cost_usd, float)


def test_status_stored_as_text(session):
    run = make_run(session)
    run.status = RunStatus.SUCCEEDED
    session.flush()
    raw = session.execute(
        text("SELECT status FROM runs WHERE id = :id"), {"id": run.id}
    ).scalar()
    assert raw == "succeeded"


@pytest.mark.parametrize("score", [0, 11])
def test_score_out_of_range_rejected(session, score):
    idea = make_idea(make_run(session))
    idea.evaluation = Evaluation(overall_score=score, overall_reason="r", summary="s")
    with pytest.raises(IntegrityError):
        session.flush()


def test_duplicate_idea_no_rejected(session):
    run = make_run(session)
    make_idea(run, idea_no=1)
    make_idea(run, idea_no=1)
    with pytest.raises(IntegrityError):
        session.flush()


def test_duplicate_project_name_rejected(session):
    make_run(session, name="same")
    session.add(Project(name="same"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_project_cascades(session):
    run = make_run(session)
    idea = make_idea(run)
    idea.challenges = [Challenge(rank=1, text="c")]
    run.llm_calls = [
        LLMCall(agent=AgentName.GENERATOR, provider="claude_sdk", success=False)
    ]
    session.flush()

    # Delete in SQL so the database's ON DELETE CASCADE does the work
    session.execute(text("DELETE FROM projects"))
    for model in (Run, Idea, Challenge, LLMCall):
        assert session.scalar(select(func.count()).select_from(model)) == 0
