"""Saves one pipeline run as it progresses, committing after each stage.

The manager reports each finished stage here; if a later stage fails, the
stages already done stay in the database.
"""

from collections.abc import Generator, Iterable
from contextlib import contextmanager
from typing import Any, Protocol, Self

import structlog
from sqlalchemy.orm import Session

from idea_generator.agents.evaluator import Criterion
from idea_generator.config import Config
from idea_generator.db import repository as repo
from idea_generator.db.models import Run, RunStatus
from idea_generator.db.repository import CallRecord

log = structlog.get_logger(__name__)


class StageRecorder(Protocol):
    """What the manager needs to save a run; RunRecorder, or a fake in tests."""

    def ideas_done(self, ideas: list[dict[str, Any]]) -> None: ...
    def challenges_done(
        self, challenges: dict[int, list[str]], errors: dict[int, str]
    ) -> None: ...
    def evaluations_done(
        self, evaluations: dict[int, dict[str, Any]], errors: dict[int, str]
    ) -> None: ...
    def calls_done(self, calls: Iterable[CallRecord]) -> None: ...
    def finish(self, status: RunStatus, error: str | None = None) -> None: ...


@contextmanager
def _committed(session: Session, stage: str) -> Generator[None]:
    """Commit what the block saved; on error roll back only this stage."""
    try:
        yield
        session.commit()
    except Exception:
        session.rollback()
        log.exception("stage_save_failed", stage=stage)
        raise
    log.debug("stage_saved", stage=stage)


class RunRecorder:
    """Writes one run's stages through the repository, one commit per stage."""

    def __init__(self, session: Session, run: Run):
        self.session = session
        self.run = run

    @classmethod
    def start(
        cls,
        session: Session,
        prompt: str,
        config: Config,
        criteria: tuple[Criterion, ...],
    ) -> Self:
        """Create the run (status `running`) in `config.run.project`, committed."""
        with _committed(session, "run"):
            project = repo.get_or_create_project(session, config.run.project)
            run = repo.create_run(session, project, prompt, config, criteria)
        return cls(session, run)

    def ideas_done(self, ideas: list[dict[str, Any]]) -> None:
        with _committed(self.session, "ideas"):
            repo.save_ideas(self.session, self.run, ideas)

    def challenges_done(
        self, challenges: dict[int, list[str]], errors: dict[int, str]
    ) -> None:
        with _committed(self.session, "challenges"):
            repo.save_challenges(self.session, self.run, challenges, errors)

    def evaluations_done(
        self, evaluations: dict[int, dict[str, Any]], errors: dict[int, str]
    ) -> None:
        with _committed(self.session, "evaluations"):
            repo.save_evaluations(self.session, self.run, evaluations, errors)

    def calls_done(self, calls: Iterable[CallRecord]) -> None:
        with _committed(self.session, "llm_calls"):
            for call in calls:
                repo.save_llm_call(self.session, self.run, call)

    def finish(self, status: RunStatus, error: str | None = None) -> None:
        with _committed(self.session, "finish"):
            repo.finish_run(self.session, self.run, status, error)
