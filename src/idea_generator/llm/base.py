"""Provider-agnostic interface that the agents use to call an LLM."""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Usage:
    """What one call cost. Fields match the `llm_calls` table.

    A provider that doesn't report a value leaves it as None.
    """

    provider: str
    model: str | None = None  # the model that answered
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    duration_ms: int | None = None
    num_turns: int | None = None


@dataclass(frozen=True)
class LLMResult:
    output: dict[str, Any]
    usage: Usage


class LLMError(Exception):
    """The LLM call failed or returned no usable output.

    `usage` is set when the model ran before the failure (the call still cost
    money), and None when it failed before that, e.g. the CLI didn't start.
    """

    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage


class LLMClient(Protocol):
    """One configured model. Each provider implements this interface.

    The model, effort and turn limit are set when the client is created.
    The system prompt and the schema are passed with each call, because
    they can change from one call to the next.
    """

    async def complete(
        self, system_prompt: str, prompt: str, schema: dict[str, Any]
    ) -> LLMResult:
        """Return JSON output that matches `schema` with its usage, or raise LLMError."""
        ...
