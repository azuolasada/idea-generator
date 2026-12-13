import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError, create_model, field_validator

from idea_generator.agents.challenger import format_idea
from idea_generator.llm import LLMClient, LLMError

log = structlog.get_logger(__name__)

MIN_SCORE = 1
MAX_SCORE = 10


@dataclass(frozen=True)
class Criterion:
    name: str
    meaning: str
    low: str
    high: str


def load_criteria(path: Path) -> tuple[Criterion, ...]:
    """Read the `[[criteria]]` blocks of a topic's TOML file."""
    with path.open("rb") as f:
        data = tomllib.load(f)

    criteria = tuple(Criterion(**c) for c in data.get("criteria", []))
    if not criteria:
        raise ValueError(f"No [[criteria]] found in {path}")

    names = [c.name for c in criteria]
    if len(set(names)) != len(names):
        raise ValueError(f"Duplicate criterion names in {path}: {names}")
    for name in names:
        if not name.isidentifier() or name.startswith("_"):
            raise ValueError(
                f"Criterion name {name!r} in {path} must be a valid identifier"
            )
    log.debug("criteria_loaded", path=str(path), names=names)
    return criteria


class Score(BaseModel):
    # `reason` comes first so the model reasons before committing to a score.
    reason: str
    score: int

    @field_validator("score")
    @classmethod
    def _in_range(cls, v: int) -> int:
        # Structured outputs may not enforce min/max, so check after parsing.
        if not MIN_SCORE <= v <= MAX_SCORE:
            raise ValueError(f"score {v} outside {MIN_SCORE}-{MAX_SCORE}")
        return v


@lru_cache
def make_evaluation_model(names: tuple[str, ...]) -> type[BaseModel]:
    """Schema with one required `Score` per criterion, plus overall and summary."""
    fields: dict[str, Any] = {name: (Score, ...) for name in names}
    criteria_model = create_model("Criteria", **fields)
    return create_model(
        "Evaluation",
        criteria=(criteria_model, ...),
        overall=(Score, ...),
        summary=(str, ...),
    )


def format_criteria(criteria: tuple[Criterion, ...]) -> str:
    blocks = "\n".join(
        f'<criterion name="{c.name}">\n'
        f"<meaning>{c.meaning}</meaning>\n"
        f"<score_1>{c.low}</score_1>\n"
        f"<score_10>{c.high}</score_10>\n"
        f"</criterion>"
        for c in criteria
    )
    return f"<criteria>\n{blocks}\n</criteria>"


def format_challenges(challenges: list[str]) -> str:
    items = "\n".join(
        f'<challenge rank="{i}">{c}</challenge>'
        for i, c in enumerate(challenges, start=1)
    )
    return f"<challenges>\n{items}\n</challenges>"


class EvaluatorAgent:
    def __init__(
        self,
        client: LLMClient,
        system_prompt: str,
        criteria: tuple[Criterion, ...],
    ):
        self.client = client
        self.system_prompt = system_prompt
        self.criteria = criteria
        self.model = make_evaluation_model(tuple(c.name for c in criteria))
        self.schema = self.model.model_json_schema()

    async def evaluate(
        self, generator_prompt: str, idea_id: int, idea: dict, challenges: list[str]
    ):
        """Score a single idea on every criterion."""
        prompt = (
            f"<request>\n{generator_prompt.strip()}\n</request>\n\n"
            f"{format_idea(idea_id, idea)}\n\n"
            f"{format_challenges(challenges)}\n\n"
            f"{format_criteria(self.criteria)}\n\n"
            f"Score this idea on every criterion, then give the overall score "
            f"and summary."
        )

        with structlog.contextvars.bound_contextvars(
            agent="evaluator", idea_id=idea_id
        ):
            try:
                result = await self.client.complete(
                    self.system_prompt, prompt, self.schema
                )
            except LLMError as e:
                return {"success": False, "result": str(e), "usage": e.usage}
            try:
                evaluation = self.model.model_validate(result.output)
            except ValidationError as e:
                # The call itself succeeded and cost money, so its usage is kept
                log.debug("evaluation_invalid", exc_info=True)
                return {
                    "success": False,
                    "result": f"idea {idea_id}: {e}",
                    "usage": result.usage,
                }

        return {
            "success": True,
            "result": {"idea_id": idea_id, **evaluation.model_dump()},
            "usage": result.usage,
        }
