import json
from functools import lru_cache
from typing import Any

import structlog
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
from claude_agent_sdk.types import EffortLevel
from pydantic import BaseModel, create_model

from idea_generator.agents._logging import log_cli_stderr, log_result

log = structlog.get_logger(__name__).bind(agent="challenger")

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
    def __init__(
        self,
        system_prompt: str,
        max_turns: int = 5,
        model: str | None = None,
        effort: EffortLevel | None = None,
    ):
        self.system_prompt = system_prompt
        self.max_turns = max_turns
        self.model = model
        self.effort: EffortLevel | None = effort
        log.debug("agent_created", model=model, effort=effort, max_turns=max_turns)

    def _options(self, n_against: int) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            output_format={
                "type": "json_schema",
                "schema": make_challenges_model(n_against).model_json_schema(),
            },
            system_prompt=self.system_prompt,
            allowed_tools=[],
            max_turns=self.max_turns,
            model=self.model,
            effort=self.effort,
            stderr=log_cli_stderr,
        )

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

        idea_log = log.bind(idea_id=idea_id)
        idea_log.debug("agent_prompt", prompt=prompt)
        async for msg in query(prompt=prompt, options=self._options(n_against)):
            if isinstance(msg, ResultMessage):
                log_result(idea_log, msg)
                if msg.is_error or msg.structured_output is None or msg.result is None:
                    return {"success": False, "result": msg}

                output = json.loads(msg.result)
                reasons = [
                    output[f"{REASON_PREFIX}{i}"] for i in range(1, n_against + 1)
                ]
                return {
                    "success": True,
                    "result": {"idea_id": idea_id, "challenges": reasons},
                }
            idea_log.debug("agent_message", type=type(msg).__name__)

        return {"success": False, "result": "No ResultMessage received"}
