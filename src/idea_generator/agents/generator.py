import json
from typing import Any

import structlog
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
from claude_agent_sdk.types import EffortLevel
from pydantic import BaseModel

from idea_generator.agents._logging import log_cli_stderr, log_result

log = structlog.get_logger(__name__).bind(agent="generator")


class Idea(BaseModel):
    title: str
    description: str


class Ideas(BaseModel):
    ideas: list[Idea]


class GeneratorAgent:
    def __init__(
        self,
        system_prompt: str,
        max_turns: int = 5,
        model: str | None = None,
        effort: EffortLevel | None = None,
    ):
        self.options = ClaudeAgentOptions(
            output_format={"type": "json_schema", "schema": Ideas.model_json_schema()},
            system_prompt=system_prompt,
            allowed_tools=[],
            max_turns=max_turns,
            model=model,
            effort=effort,
            stderr=log_cli_stderr,
        )
        log.debug("agent_created", model=model, effort=effort, max_turns=max_turns)

    async def generate(self, prompt: str, n_ideas: int) -> dict[str, Any]:
        final_prompt = prompt + f" Generate {n_ideas}."
        log.debug("agent_prompt", prompt=final_prompt)
        async for msg in query(prompt=final_prompt, options=self.options):
            if isinstance(msg, ResultMessage):
                log_result(log, msg)
                if msg.is_error or msg.structured_output is None or msg.result is None:
                    return {"success": False, "result": msg}
                else:
                    return {"success": True, "result": json.loads(msg.result)}
            else:
                log.debug("agent_message", type=type(msg).__name__)

        return {"success": False, "result": "No ResultMessage received"}
