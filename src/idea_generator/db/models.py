"""Database tables.

projects 1─* runs 1─* ideas 1─* challenges
              │          └─1 evaluations 1─* criterion_scores
              └─* llm_calls *─0..1 ideas

Postgres only. Tables are created at app startup with `create_all`, which adds
missing tables but never changes existing ones: a new column needs a migration.
"""

import enum
import uuid
from datetime import datetime
from typing import Any, ClassVar

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MIN_SCORE = 1
MAX_SCORE = 10
_SCORE_RANGE = f"BETWEEN {MIN_SCORE} AND {MAX_SCORE}"


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _enum(cls: type[enum.Enum]) -> Enum:
    # Stored as text with a CHECK constraint, not a Postgres ENUM type,
    # so adding a value later doesn't need ALTER TYPE.
    return Enum(
        cls,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda e: [m.value for m in e],
    )


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONB,
        list[dict[str, Any]]: JSONB,
        uuid.UUID: UUID(as_uuid=True),
    }


class RunStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class AgentName(enum.StrEnum):
    GENERATOR = "generator"
    CHALLENGER = "challenger"
    EVALUATOR = "evaluator"


class Project(Base):
    """One idea list that is iterated on; each run is one iteration."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = _created_at()

    runs: Mapped[list[Run]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )


class Run(Base):
    """One execution of the pipeline, with copies of what produced it."""

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[RunStatus] = mapped_column(
        _enum(RunStatus), default=RunStatus.RUNNING
    )
    error: Mapped[str | None] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    config: Mapped[dict[str, Any]]  # Config.model_dump(mode="json")
    criteria: Mapped[list[dict[str, Any]]]  # name, meaning, low, high
    started_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project] = relationship(back_populates="runs")
    ideas: Mapped[list[Idea]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Idea.idea_no",
    )
    llm_calls: Mapped[list[LLMCall]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )


class Idea(Base):
    __tablename__ = "ideas"
    __table_args__ = (UniqueConstraint("run_id", "idea_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    idea_no: Mapped[int]  # position within the run, from 1
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    challenge_error: Mapped[str | None] = mapped_column(Text)
    evaluation_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()

    run: Mapped[Run] = relationship(back_populates="ideas")
    challenges: Mapped[list[Challenge]] = relationship(
        back_populates="idea",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Challenge.rank",
    )
    evaluation: Mapped[Evaluation | None] = relationship(
        back_populates="idea", cascade="all, delete-orphan", passive_deletes=True
    )


class Challenge(Base):
    __tablename__ = "challenges"
    __table_args__ = (UniqueConstraint("idea_id", "rank"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    idea_id: Mapped[int] = mapped_column(
        ForeignKey("ideas.id", ondelete="CASCADE"), index=True
    )
    rank: Mapped[int]  # 1 = most serious
    text: Mapped[str] = mapped_column(Text)

    idea: Mapped[Idea] = relationship(back_populates="challenges")


class Evaluation(Base):
    __tablename__ = "evaluations"
    __table_args__ = (
        CheckConstraint(f"overall_score {_SCORE_RANGE}", name="overall_score_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    idea_id: Mapped[int] = mapped_column(
        ForeignKey("ideas.id", ondelete="CASCADE"), unique=True
    )
    overall_score: Mapped[int] = mapped_column(index=True)
    overall_reason: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)

    idea: Mapped[Idea] = relationship(back_populates="evaluation")
    scores: Mapped[list[CriterionScore]] = relationship(
        back_populates="evaluation", cascade="all, delete-orphan", passive_deletes=True
    )


class CriterionScore(Base):
    __tablename__ = "criterion_scores"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "criterion"),
        CheckConstraint(f"score {_SCORE_RANGE}", name="score_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("evaluations.id", ondelete="CASCADE"), index=True
    )
    criterion: Mapped[str] = mapped_column(Text)
    score: Mapped[int]
    reason: Mapped[str] = mapped_column(Text)

    evaluation: Mapped[Evaluation] = relationship(back_populates="scores")


class LLMCall(Base):
    """One LLM call, failed ones included: they can cost money too.

    Totals (per run, model or agent) are computed with SUM queries, not stored.
    """

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    # Empty for the generator call, which runs before any idea exists
    idea_id: Mapped[int | None] = mapped_column(
        ForeignKey("ideas.id", ondelete="CASCADE"), index=True
    )
    agent: Mapped[AgentName] = mapped_column(_enum(AgentName))
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)  # the model that answered
    success: Mapped[bool]
    error: Mapped[str | None] = mapped_column(Text)
    # As reported by the provider; on a Claude subscription it's the API-equivalent price
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6, asdecimal=False))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cache_read_tokens: Mapped[int | None]
    cache_write_tokens: Mapped[int | None]
    duration_ms: Mapped[int | None]
    num_turns: Mapped[int | None]
    created_at: Mapped[datetime] = _created_at()

    run: Mapped[Run] = relationship(back_populates="llm_calls")
