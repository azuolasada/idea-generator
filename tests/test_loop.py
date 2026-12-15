"""The iteration loop, with the database and the pipeline replaced by fakes."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from idea_generator import loop
from idea_generator.agents.generator import PreviousIdea
from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.loop import LoopSummary


@pytest.fixture
def run_loop(monkeypatch):
    """Run the loop with one outcome per iteration: None, or an error to raise.

    Every run adds one idea to the fake project, even if it then fails.
    `run_loop.histories` has the titles that each run was given.
    """
    ideas: list[PreviousIdea] = []
    histories: list[list[str]] = []

    def run(*outcomes: BaseException | None) -> LoopSummary:
        config = load_config(CONFIG_PATH)
        n_iterations = {"n_iterations": len(outcomes)}
        config = config.model_copy(
            update={"run": config.run.model_copy(update=n_iterations)}
        )
        remaining = iter(outcomes)

        async def start_generation(prompt, config, criteria, recorder, history):
            histories.append([idea.title for idea in history])
            ideas.append(PreviousIdea(f"idea {len(histories)}"))
            outcome = next(remaining)
            if outcome is not None:
                raise outcome

        monkeypatch.setattr(loop, "start_generation", start_generation)
        session = cast(Any, None)  # only passed on to the fakes
        return asyncio.run(loop.run_iterations(session, "p", config, ()))

    def start(*_):
        return SimpleNamespace(run=SimpleNamespace(id=uuid.uuid4()))

    monkeypatch.setattr(loop.repo, "load_history", lambda *_: list(ideas))
    monkeypatch.setattr(loop.RunRecorder, "start", start)
    run.histories = histories  # type: ignore[attr-defined]
    return run


def test_each_iteration_sees_the_ideas_before_it(run_loop):
    assert run_loop(None, None, None) == LoopSummary(succeeded=3)
    assert run_loop.histories == [[], ["idea 1"], ["idea 1", "idea 2"]]


def test_single_failures_are_skipped(run_loop):
    """A success in between resets the count, so two failures don't stop it."""
    summary = run_loop(RuntimeError("a"), None, RuntimeError("b"), None)
    assert summary == LoopSummary(succeeded=2, failed=2)


def test_two_failures_in_a_row_stop_the_loop(run_loop):
    summary = run_loop(None, RuntimeError("a"), RuntimeError("b"), None)

    assert summary == LoopSummary(succeeded=1, failed=2, stopped_early=True)
    assert len(run_loop.histories) == 3  # the fourth iteration never ran


def test_failing_on_the_last_iterations_is_not_an_early_stop(run_loop):
    summary = run_loop(None, RuntimeError("a"), RuntimeError("b"))
    assert summary == LoopSummary(succeeded=1, failed=2)


def test_ctrl_c_stops_the_loop(run_loop):
    with pytest.raises(KeyboardInterrupt):
        run_loop(KeyboardInterrupt(), None)
    assert len(run_loop.histories) == 1
