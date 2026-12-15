"""Runs the pipeline several times in a row on one project.

Each iteration is a normal run. It sees every idea the project has so far,
including the ones from the iterations before it.
"""

from dataclasses import dataclass

import structlog
from sqlalchemy.orm import Session

from idea_generator.agents.evaluator import Criterion
from idea_generator.config import Config
from idea_generator.db import repository as repo
from idea_generator.db.recorder import RunRecorder
from idea_generator.manager import start_generation

log = structlog.get_logger(__name__)

# One failure can be temporary (e.g. a rate limit); two in a row usually mean
# that something is broken, so more runs would fail too
MAX_FAILURES_IN_A_ROW = 2


@dataclass
class LoopSummary:
    succeeded: int = 0
    failed: int = 0
    stopped_early: bool = False  # gave up with iterations still left


async def run_iterations(
    session: Session,
    prompt: str,
    config: Config,
    criteria: tuple[Criterion, ...],
) -> LoopSummary:
    """Run the pipeline `config.run.n_iterations` times, one after another.

    A failed run is skipped. The loop stops after MAX_FAILURES_IN_A_ROW, or on
    Ctrl+C. Errors outside a run (history can't be read, run can't be created)
    are raised: without the database there is nothing to continue with.
    """
    n_iterations = config.run.n_iterations
    summary = LoopSummary()
    failures_in_a_row = 0

    for iteration in range(1, n_iterations + 1):
        # Loaded every time, so it includes the previous iteration's ideas
        history = repo.load_history(session, config.run.project)
        recorder = RunRecorder.start(session, prompt, config, criteria)

        # Every log line of this run carries the run's id, as stored in the DB
        with structlog.contextvars.bound_contextvars(
            run_id=recorder.run.id.hex[:8], iteration=iteration
        ):
            log.info("run_created", project=config.run.project)
            try:
                await start_generation(prompt, config, criteria, recorder, history)
            except Exception:  # already saved on the run by start_generation
                log.exception("iteration_failed")
                summary.failed += 1
                failures_in_a_row += 1
            else:
                summary.succeeded += 1
                failures_in_a_row = 0

        if failures_in_a_row >= MAX_FAILURES_IN_A_ROW and iteration < n_iterations:
            summary.stopped_early = True
            break

    log.info(
        "loop_finished",
        n_iterations=n_iterations,
        succeeded=summary.succeeded,
        failed=summary.failed,
        stopped_early=summary.stopped_early,
    )
    return summary
