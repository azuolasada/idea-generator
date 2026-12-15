"""Writes pipeline runs to the database and reads a project's earlier ideas.

The app calls these instead of using SQLAlchemy directly. The write functions
only add and flush: the caller commits, so it can commit after each stage
and keep the finished stages if a later one fails.
"""

import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from idea_generator.agents.evaluator import Criterion
from idea_generator.agents.generator import PreviousIdea
from idea_generator.config import Config
from idea_generator.db.models import (
    AgentName,
    Challenge,
    CriterionScore,
    Evaluation,
    Idea,
    LLMCall,
    Project,
    Run,
    RunStatus,
)
from idea_generator.llm import Usage


@dataclass(frozen=True)
class CallRecord:
    """One LLM call as the manager saw it, ready to save as an `llm_calls` row.

    `usage` is None when the call failed before the model ran; the row is
    still saved, with the error and no cost.
    """

    agent: AgentName
    provider: str
    success: bool
    idea_no: int | None = None  # None for the generator call
    error: str | None = None
    usage: Usage | None = None


def get_or_create_project(session: Session, name: str) -> Project:
    project = session.scalar(select(Project).where(Project.name == name))
    if project is None:
        project = Project(name=name)
        session.add(project)
        session.flush()
    return project


def load_history(session: Session, project_name: str) -> list[PreviousIdea]:
    """Every idea generated in the project so far, oldest first.

    Includes ideas of failed runs and ideas without an evaluation: they were
    still generated, so they shouldn't come up again. Empty for a new project.
    """
    rows = session.execute(
        select(Idea.title, Evaluation.overall_score, Evaluation.overall_reason)
        .join(Idea.run)
        .join(Run.project)
        .outerjoin(Idea.evaluation)
        .where(Project.name == project_name)
        .order_by(Idea.id)
    )
    return [
        PreviousIdea(title=title, score=score, reason=reason)
        for title, score, reason in rows
    ]


def create_run(
    session: Session,
    project: Project,
    prompt: str,
    config: Config,
    criteria: tuple[Criterion, ...],
) -> Run:
    """A new run in status `running`, with copies of what produced it."""
    run = Run(
        project=project,
        status=RunStatus.RUNNING,
        prompt=prompt,
        config=config.model_dump(mode="json"),
        criteria=[dataclasses.asdict(c) for c in criteria],
    )
    session.add(run)
    session.flush()
    return run


def save_ideas(session: Session, run: Run, ideas: list[dict[str, Any]]) -> None:
    """One row per generated idea; `idea_id` from the manager becomes `idea_no`."""
    for idea in ideas:
        run.ideas.append(
            Idea(
                idea_no=idea["idea_id"],
                title=idea["title"],
                description=idea["description"],
            )
        )
    session.flush()


def _ideas_by_no(run: Run, idea_nos: set[int]) -> dict[int, Idea]:
    ideas = {idea.idea_no: idea for idea in run.ideas}
    unknown = idea_nos - ideas.keys()
    if unknown:
        raise ValueError(f"Run {run.id} has no ideas with idea_no {sorted(unknown)}")
    return ideas


def save_challenges(
    session: Session,
    run: Run,
    challenges: dict[int, list[str]],
    errors: dict[int, str],
) -> None:
    """Challenges per idea_no, ranked 1..n in the given order; or why it failed."""
    ideas = _ideas_by_no(run, challenges.keys() | errors.keys())
    for idea_no, texts in challenges.items():
        ideas[idea_no].challenges = [
            Challenge(rank=rank, text=text) for rank, text in enumerate(texts, start=1)
        ]
    for idea_no, error in errors.items():
        ideas[idea_no].challenge_error = error
    session.flush()


def save_evaluations(
    session: Session,
    run: Run,
    evaluations: dict[int, dict[str, Any]],
    errors: dict[int, str],
) -> None:
    """Evaluations per idea_no, in the evaluator's shape
    (`{criteria: {name: {score, reason}}, overall: {score, reason}, summary}`);
    or why it failed."""
    ideas = _ideas_by_no(run, evaluations.keys() | errors.keys())
    for idea_no, ev in evaluations.items():
        ideas[idea_no].evaluation = Evaluation(
            overall_score=ev["overall"]["score"],
            overall_reason=ev["overall"]["reason"],
            summary=ev["summary"],
            scores=[
                CriterionScore(criterion=name, score=s["score"], reason=s["reason"])
                for name, s in ev["criteria"].items()
            ],
        )
    for idea_no, error in errors.items():
        ideas[idea_no].evaluation_error = error
    session.flush()


def save_llm_call(session: Session, run: Run, call: CallRecord) -> None:
    idea_id = None
    if call.idea_no is not None:
        idea_id = _ideas_by_no(run, {call.idea_no})[call.idea_no].id

    usage = call.usage
    run.llm_calls.append(
        LLMCall(
            agent=call.agent,
            idea_id=idea_id,
            # The provider that answered, if known; otherwise the configured one
            provider=usage.provider if usage else call.provider,
            success=call.success,
            error=call.error,
            model=usage.model if usage else None,
            cost_usd=usage.cost_usd if usage else None,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            cache_read_tokens=usage.cache_read_tokens if usage else None,
            cache_write_tokens=usage.cache_write_tokens if usage else None,
            duration_ms=usage.duration_ms if usage else None,
            num_turns=usage.num_turns if usage else None,
        )
    )
    session.flush()


def finish_run(
    session: Session, run: Run, status: RunStatus, error: str | None = None
) -> None:
    run.status = status
    run.error = error
    run.finished_at = datetime.now(UTC)
    session.flush()
