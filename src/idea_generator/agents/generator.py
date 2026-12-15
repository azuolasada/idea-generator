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


def format_history(history: list[PreviousIdea]) -> str:
    """Every previous idea; the ones never evaluated have no score or reason."""
    lines = []
    for idea in history:
        score = f' score="{idea.score}"' if idea.score is not None else ""
        reason = f"<reason>{idea.reason}</reason>" if idea.reason else ""
        lines.append(f"<idea{score}><title>{idea.title}</title>{reason}</idea>")
    ideas = "\n".join(lines)
    return f'<previous_ideas count="{len(history)}">\n{ideas}\n</previous_ideas>'


def build_prompt(
    prompt: str, n_ideas: int, history: list[PreviousIdea] | None = None
) -> str:
    """The request, plus the project's previous ideas when there are any."""
    if not history:
        return prompt + f" Generate {n_ideas}."
    return (
        f"<request>\n{prompt.strip()}\n</request>\n\n"
        f"{format_history(history)}\n\n"
        f"Generate {n_ideas} new ideas for the request. Do not repeat, rename or "
        f"slightly vary any previous idea. Use the scores and reasons to learn what "
        f"works, but explore new directions rather than copying the best ideas."
    )


class GeneratorAgent:
    def __init__(self, client: LLMClient, system_prompt: str):
        self.client = client
        self.system_prompt = system_prompt
        self.schema = Ideas.model_json_schema()

    async def generate(
        self, prompt: str, n_ideas: int, history: list[PreviousIdea] | None = None
    ) -> dict[str, Any]:
        final_prompt = build_prompt(prompt, n_ideas, history)
        with structlog.contextvars.bound_contextvars(agent="generator"):
            try:
                result = await self.client.complete(
                    self.system_prompt, final_prompt, self.schema
                )
            except LLMError as e:
                return {"success": False, "result": str(e), "usage": e.usage}
        return {"success": True, "result": result.output, "usage": result.usage}
