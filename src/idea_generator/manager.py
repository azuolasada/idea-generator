import asyncio
import time
from dataclasses import dataclass, field

import structlog

from idea_generator.agents.challenger import ChallengerAgent
from idea_generator.agents.evaluator import Criterion, EvaluatorAgent
from idea_generator.agents.generator import GeneratorAgent
from idea_generator.config import AgentConfig, Config
from idea_generator.db.models import AgentName, RunStatus
from idea_generator.db.recorder import StageRecorder
from idea_generator.db.repository import CallRecord
from idea_generator.llm import create_client
from idea_generator.results import build_results, save_results

log = structlog.get_logger(__name__)


def agent_kwargs(agent: AgentConfig) -> dict:
    """Constructor arguments shared by every agent."""
    return {
        "client": create_client(agent),
        "system_prompt": agent.read_system_prompt(),
    }


@dataclass
class StageResult[T]:
    """One parallel stage: results and errors per idea_id, plus every LLM call."""

    ok: dict[int, T] = field(default_factory=dict)
    errors: dict[int, str] = field(default_factory=dict)
    calls: list[CallRecord] = field(default_factory=list)


class GenerationFailed(ValueError):
    """The generator produced no ideas. `call` still records what it cost."""

    def __init__(self, message: str, call: CallRecord):
        super().__init__(message)
        self.call = call


def call_record(
    agent: AgentName,
    agent_config: AgentConfig,
    response: dict,
    idea_no: int | None = None,
    error: str | None = None,
) -> CallRecord:
    """The LLM call behind one agent response.

    `error` overrides the response's own result, for a call that succeeded
    but whose output the manager still rejects (e.g. no ideas).
    """
    success = response["success"] and error is None
    return CallRecord(
        agent=agent,
        provider=agent_config.provider,
        success=success,
        idea_no=idea_no,
        error=None if success else (error or str(response["result"])),
        usage=response.get("usage"),
    )


async def run_generator(prompt: str, config: Config) -> tuple[list[dict], CallRecord]:
    """Generate ideas and number them from 1, with the call's record.

    Raises GenerationFailed (carrying the call) if nothing comes back.
    """
    agent_config = config.agents.generator
    generator = GeneratorAgent(**agent_kwargs(agent_config))
    response = await generator.generate(prompt=prompt, n_ideas=config.run.n_ideas)
    if not response["success"]:
        log.error("generator_failed", reason=str(response["result"]))
        call = call_record(AgentName.GENERATOR, agent_config, response)
        raise GenerationFailed(str(response["result"]), call)

    ideas = response["result"]["ideas"]
    if not ideas:
        log.error("generator_failed", reason="no ideas returned")
        error = "Generator returned no ideas"
        call = call_record(AgentName.GENERATOR, agent_config, response, error=error)
        raise GenerationFailed(error, call)

    log.info("ideas_generated", count=len(ideas))
    numbered = [{"idea_id": i, **idea} for i, idea in enumerate(ideas, start=1)]
    return numbered, call_record(AgentName.GENERATOR, agent_config, response)


async def run_challenger(
    prompt: str, ideas: list[dict], config: Config
) -> StageResult[list[str]]:
    """Challenge every idea in parallel; a failed idea gets an error instead."""
    agent_config = config.agents.challenger
    challenger = ChallengerAgent(**agent_kwargs(agent_config))
    responses = await asyncio.gather(
        *(
            challenger.challenge(
                generator_prompt=prompt,
                idea_id=idea["idea_id"],
                idea=idea,
                n_against=config.run.n_against,
            )
            for idea in ideas
        )
    )

    stage: StageResult[list[str]] = StageResult()
    for idea, response in zip(ideas, responses, strict=True):
        idea_id = idea["idea_id"]
        stage.calls.append(
            call_record(AgentName.CHALLENGER, agent_config, response, idea_no=idea_id)
        )
        if response["success"]:
            stage.ok[idea_id] = response["result"]["challenges"]
        else:
            reason = str(response["result"])
            log.warning("challenge_failed", idea_id=idea_id, reason=reason)
            stage.errors[idea_id] = reason

    log.info("challenges_done", ok=len(stage.ok), total=len(ideas))
    return stage


async def run_evaluator(
    prompt: str,
    ideas: list[dict],
    challenges: dict[int, list[str]],
    criteria: tuple[Criterion, ...],
    config: Config,
) -> StageResult[dict]:
    """Score challenged ideas in parallel; a failed idea gets an error instead.

    Ideas without challenges (their challenge failed) are skipped: they get
    neither a result nor an evaluation error.
    """
    agent_config = config.agents.evaluator
    evaluator = EvaluatorAgent(**agent_kwargs(agent_config), criteria=criteria)

    to_evaluate = [
        (idea, challenges[idea["idea_id"]])
        for idea in ideas
        if idea["idea_id"] in challenges
    ]
    skipped = [idea["idea_id"] for idea in ideas if idea["idea_id"] not in challenges]
    if skipped:
        log.info("ideas_skipped", idea_ids=skipped, reason="challenge failed")

    responses = await asyncio.gather(
        *(
            evaluator.evaluate(
                generator_prompt=prompt,
                idea_id=idea["idea_id"],
                idea=idea,
                challenges=idea_challenges,
            )
            for idea, idea_challenges in to_evaluate
        )
    )

    stage: StageResult[dict] = StageResult()
    for (idea, _), response in zip(to_evaluate, responses, strict=True):
        idea_id = idea["idea_id"]
        stage.calls.append(
            call_record(AgentName.EVALUATOR, agent_config, response, idea_no=idea_id)
        )
        if response["success"]:
            stage.ok[idea_id] = response["result"]
        else:
            reason = str(response["result"])
            log.warning("evaluation_failed", idea_id=idea_id, reason=reason)
            stage.errors[idea_id] = reason

    log.info("evaluations_done", ok=len(stage.ok), total=len(to_evaluate))
    return stage


def _record_failure(recorder: StageRecorder, error: BaseException) -> None:
    """Mark the run failed, saving a failed generator call first.

    A failure here (e.g. the DB is gone) is only logged, so the caller still
    sees the original error.
    """
    try:
        if isinstance(error, GenerationFailed):
            recorder.calls_done([error.call])
        recorder.finish(RunStatus.FAILED, f"{type(error).__name__}: {error}")
    except Exception:
        log.exception("run_failure_not_saved")


async def start_generation(
    generation_prompt: str,
    config: Config,
    criteria: tuple[Criterion, ...],
    recorder: StageRecorder,
):
    """Run generator → challenger → evaluator and record how the run ended.

    Each stage is saved through `recorder` as soon as it finishes, together
    with its LLM calls, so a later failure keeps the earlier stages. The run
    ends as `succeeded`, or `failed` with the error, which is then re-raised.
    """
    try:
        await _run_stages(generation_prompt, config, criteria, recorder)
    except BaseException as e:  # also Ctrl+C / cancellation: the run didn't finish
        _record_failure(recorder, e)
        raise
    recorder.finish(RunStatus.SUCCEEDED)


async def _run_stages(
    generation_prompt: str,
    config: Config,
    criteria: tuple[Criterion, ...],
    recorder: StageRecorder,
):
    log.debug("config_loaded", config=config.model_dump(mode="json"))

    started = time.perf_counter()
    log.info(
        "run_started",
        n_ideas=config.run.n_ideas,
        n_against=config.run.n_against,
        criteria=str(config.run.criteria),
        output=str(config.run.output),
    )

    ideas, generator_call = await run_generator(generation_prompt, config)
    recorder.ideas_done(ideas)
    recorder.calls_done([generator_call])

    challenges = await run_challenger(generation_prompt, ideas, config)
    recorder.challenges_done(challenges.ok, challenges.errors)
    recorder.calls_done(challenges.calls)

    evaluations = await run_evaluator(
        generation_prompt, ideas, challenges.ok, criteria, config
    )
    recorder.evaluations_done(evaluations.ok, evaluations.errors)
    recorder.calls_done(evaluations.calls)

    # build_results expects every idea, with None where a stage failed
    results = build_results(
        ideas,
        {i["idea_id"]: challenges.ok.get(i["idea_id"]) for i in ideas},
        {i["idea_id"]: evaluations.ok.get(i["idea_id"]) for i in ideas},
    )
    save_results(results, config.run.output)

    log.info(
        "run_finished",
        n_ideas=len(ideas),
        n_challenged=len(challenges.ok),
        n_evaluated=len(evaluations.ok),
        duration_s=round(time.perf_counter() - started, 2),
    )
