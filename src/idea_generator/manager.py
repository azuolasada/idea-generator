import asyncio
import time

import structlog

from idea_generator.agents.challenger import ChallengerAgent
from idea_generator.agents.evaluator import Criterion, EvaluatorAgent, load_criteria
from idea_generator.agents.generator import GeneratorAgent
from idea_generator.config import AgentConfig, Config, load_config
from idea_generator.results import build_results, save_results

log = structlog.get_logger(__name__)


def agent_kwargs(agent: AgentConfig) -> dict:
    """Constructor arguments shared by every agent."""
    return {
        "system_prompt": agent.read_system_prompt(),
        "max_turns": agent.max_turns,
        "model": agent.model,
        "effort": agent.effort,
    }


async def run_generator(prompt: str, config: Config) -> list[dict]:
    """Generate ideas and number them from 1. Fails only if nothing comes back."""
    generator = GeneratorAgent(**agent_kwargs(config.agents.generator))
    response = await generator.generate(prompt=prompt, n_ideas=config.run.n_ideas)
    if not response["success"]:
        log.error("generator_failed", reason=str(response["result"]))
        raise ValueError(response["result"])

    ideas = response["result"]["ideas"]
    if not ideas:
        log.error("generator_failed", reason="no ideas returned")
        raise ValueError("Generator returned no ideas")
    log.info("ideas_generated", count=len(ideas))
    return [{"idea_id": i, **idea} for i, idea in enumerate(ideas, start=1)]


async def run_challenger(
    prompt: str, ideas: list[dict], config: Config
) -> dict[int, list[str] | None]:
    """Challenge every idea in parallel. A failed idea maps to None."""
    challenger = ChallengerAgent(**agent_kwargs(config.agents.challenger))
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

    challenges: dict[int, list[str] | None] = {}
    for idea, response in zip(ideas, responses, strict=True):
        if response["success"]:
            challenges[idea["idea_id"]] = response["result"]["challenges"]
        else:
            log.warning(
                "challenge_failed",
                idea_id=idea["idea_id"],
                reason=str(response["result"]),
            )
            challenges[idea["idea_id"]] = None

    ok = sum(c is not None for c in challenges.values())
    log.info("challenges_done", ok=ok, total=len(ideas))
    return challenges


async def run_evaluator(
    prompt: str,
    ideas: list[dict],
    challenges: dict[int, list[str] | None],
    criteria: tuple[Criterion, ...],
    config: Config,
) -> dict[int, dict | None]:
    """Score challenged ideas in parallel. Skipped or failed ideas map to None."""
    evaluator = EvaluatorAgent(
        **agent_kwargs(config.agents.evaluator), criteria=criteria
    )
    evaluations: dict[int, dict | None] = {idea["idea_id"]: None for idea in ideas}

    # Ideas whose challenges failed are skipped
    to_evaluate = [
        (idea, idea_challenges)
        for idea in ideas
        if (idea_challenges := challenges.get(idea["idea_id"])) is not None
    ]
    skipped = [
        idea["idea_id"] for idea in ideas if challenges.get(idea["idea_id"]) is None
    ]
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

    for (idea, _), response in zip(to_evaluate, responses, strict=True):
        if response["success"]:
            evaluations[idea["idea_id"]] = response["result"]
        else:
            log.warning(
                "evaluation_failed",
                idea_id=idea["idea_id"],
                reason=str(response["result"]),
            )

    ok = sum(e is not None for e in evaluations.values())
    log.info("evaluations_done", ok=ok, total=len(to_evaluate))
    return evaluations


async def start_generation(generation_prompt: str, config: Config | None = None):
    # Load config and criteria first so a broken setup fails before any API calls
    config = config or load_config()
    log.debug("config_loaded", config=config.model_dump(mode="json"))
    criteria = load_criteria(config.run.criteria)

    started = time.perf_counter()
    log.info(
        "run_started",
        n_ideas=config.run.n_ideas,
        n_against=config.run.n_against,
        criteria=str(config.run.criteria),
        output=str(config.run.output),
    )

    ideas = await run_generator(generation_prompt, config)
    challenges = await run_challenger(generation_prompt, ideas, config)
    evaluations = await run_evaluator(
        generation_prompt, ideas, challenges, criteria, config
    )

    results = build_results(ideas, challenges, evaluations)
    save_results(results, config.run.output)

    log.info(
        "run_finished",
        n_ideas=len(ideas),
        n_challenged=sum(c is not None for c in challenges.values()),
        n_evaluated=sum(e is not None for e in evaluations.values()),
        duration_s=round(time.perf_counter() - started, 2),
    )
