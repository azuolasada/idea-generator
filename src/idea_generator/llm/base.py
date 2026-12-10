"""Provider-agnostic interface that the agents use to call an LLM."""

from typing import Any, Protocol


class LLMError(Exception):
    """The LLM call failed or returned no usable output."""


class LLMClient(Protocol):
    """One configured model. Each provider implements this interface.

    The model, effort and turn limit are set when the client is created.
    The system prompt and the schema are passed with each call, because
    they can change from one call to the next.
    """

    async def complete(
        self, system_prompt: str, prompt: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        """Return JSON output that matches `schema`, or raise LLMError."""
        ...
