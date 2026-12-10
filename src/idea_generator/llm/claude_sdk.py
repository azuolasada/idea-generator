"""LLMClient implemented with the Claude Agent SDK."""

import json
from typing import Any

import structlog
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKError, ResultMessage, query
from claude_agent_sdk.types import EffortLevel

from idea_generator.llm.base import LLMError

log = structlog.get_logger(__name__).bind(provider="claude_sdk")
_cli_log = structlog.get_logger("idea_generator.cli")


def _log_cli_stderr(line: str) -> None:
    """Route the Claude CLI subprocess's stderr into logging (visible in debug only)."""
    _cli_log.debug("cli_stderr", line=line.rstrip())


def _log_result(msg: ResultMessage) -> None:
    """Prod-level summary of one call: cost, latency, turns; plus errors."""
    log.info(
        "agent_result",
        models=sorted(msg.model_usage or {}),
        duration_ms=msg.duration_ms,
        num_turns=msg.num_turns,
        total_cost_usd=msg.total_cost_usd,
        is_error=msg.is_error,
    )
    if msg.is_error:
        log.warning(
            "agent_error",
            subtype=msg.subtype,
            stop_reason=msg.stop_reason,
            errors=msg.errors,
            api_error_status=msg.api_error_status,
            terminal_reason=msg.terminal_reason,
        )
    log.debug("agent_raw_result", result=msg.result)


class ClaudeSDKClient:
    def __init__(
        self,
        model: str | None = None,
        effort: EffortLevel | None = None,
        max_turns: int = 5,
    ):
        self.model = model
        self.effort: EffortLevel | None = effort
        self.max_turns = max_turns
        log.debug("client_created", model=model, effort=effort, max_turns=max_turns)

    def _options(
        self, system_prompt: str, schema: dict[str, Any]
    ) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            output_format={"type": "json_schema", "schema": schema},
            system_prompt=system_prompt,
            allowed_tools=[],
            max_turns=self.max_turns,
            model=self.model,
            effort=self.effort,
            stderr=_log_cli_stderr,
        )

    async def complete(
        self, system_prompt: str, prompt: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        log.debug("agent_prompt", prompt=prompt)
        options = self._options(system_prompt, schema)
        try:
            async for msg in query(prompt=prompt, options=options):
                if isinstance(msg, ResultMessage):
                    return self._parse(msg)
                log.debug("agent_message", type=type(msg).__name__)
        except ClaudeSDKError as e:
            raise LLMError(f"Claude SDK failed: {e}") from e

        raise LLMError("No ResultMessage received")

    @staticmethod
    def _parse(msg: ResultMessage) -> dict[str, Any]:
        _log_result(msg)
        if msg.is_error:
            raise LLMError(
                f"Claude returned an error: {msg.result!r} (subtype={msg.subtype}, "
                f"stop_reason={msg.stop_reason}, errors={msg.errors})"
            )
        if msg.structured_output is None or msg.result is None:
            raise LLMError("Claude returned no structured output")
        try:
            output = json.loads(msg.result)
        except json.JSONDecodeError as e:
            raise LLMError(f"Claude returned invalid JSON: {e}") from e
        if not isinstance(output, dict):
            raise LLMError(f"Expected a JSON object, got {type(output).__name__}")
        return output
