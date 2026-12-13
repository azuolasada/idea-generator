from functools import lru_cache
from typing import Any

import structlog
from pydantic import BaseModel, create_model

from idea_generator.llm import LLMClient, LLMError

log = structlog.get_logger(__name__)

REASON_PREFIX = "against_reason_"


@lru_cache
def make_challenges_model(n_against: int) -> type[BaseModel]:
    """Schema with exactly `n_against` required reason fields.

    Structured outputs can't enforce an array length (only minItems 0/1),
    but every required field must be filled, so this fixes the count.
    """
    fields: dict[str, Any] = {
        f"{REASON_PREFIX}{i}": (str, ...) for i in range(1, n_against + 1)
    }
    return create_model("Challenges", **fields)


def format_idea(idea_id: int, idea: dict) -> str:
    return (
        f'<idea id="{idea_id}">\n'
        f"<title>{idea['title']}</title>\n"
        f"<description>{idea['description']}</description>\n"
        f"</idea>"
    )


class ChallengerAgent:
    def __init__(self, client: LLMClient, system_prompt: str):
        self.client = client
        self.system_prompt = system_prompt

    async def challenge(
        self, generator_prompt: str, idea_id: int, idea: dict, n_against: int
    ):
        """Challenge a single idea with exactly `n_against` reasons."""
        prompt = (
            f"<request>\n{generator_prompt.strip()}\n</request>\n\n"
            f"{format_idea(idea_id, idea)}\n\n"
            f"Give exactly {n_against} challenges against this idea, "
            f"one per field from {REASON_PREFIX}1 to {REASON_PREFIX}{n_against}, "
            f"ordered from most to least serious."
        )

        schema = make_challenges_model(n_against).model_json_schema()
        with structlog.contextvars.bound_contextvars(
            agent="challenger", idea_id=idea_id
        ):
            try:
                result = await self.client.complete(self.system_prompt, prompt, schema)
            except LLMError as e:
                return {"success": False, "result": str(e), "usage": e.usage}
            try:
                reasons = [
                    result.output[f"{REASON_PREFIX}{i}"]
                    for i in range(1, n_against + 1)
                ]
            except KeyError as e:
                # The call itself succeeded and cost money, so its usage is kept
                log.debug("challenges_invalid", exc_info=True)
                return {
                    "success": False,
                    "result": f"missing field {e}",
                    "usage": result.usage,
                }

        return {
            "success": True,
            "result": {"idea_id": idea_id, "challenges": reasons},
            "usage": result.usage,
        }
