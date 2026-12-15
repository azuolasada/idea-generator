from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import BaseModel

from idea_generator.llm import LLMClient, LLMError

log = structlog.get_logger(__name__)


class Idea(BaseModel):
    title: str
    description: str


class Ideas(BaseModel):
    ideas: list[Idea]


@dataclass(frozen=True)
class PreviousIdea:
    """An idea from an earlier run of the project, with how it was scored.

    `score` and `reason` are the overall ones; None if it was never evaluated.
    """

    title: str
    score: int | None = None
    reason: str | None = None


class GeneratorAgent:
    def __init__(self, client: LLMClient, system_prompt: str):
        self.client = client
        self.system_prompt = system_prompt
        self.schema = Ideas.model_json_schema()

    async def generate(self, prompt: str, n_ideas: int) -> dict[str, Any]:
        final_prompt = prompt + f" Generate {n_ideas}."
        with structlog.contextvars.bound_contextvars(agent="generator"):
            try:
                result = await self.client.complete(
                    self.system_prompt, final_prompt, self.schema
                )
            except LLMError as e:
                return {"success": False, "result": str(e), "usage": e.usage}
        return {"success": True, "result": result.output, "usage": result.usage}
