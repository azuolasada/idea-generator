"""LLM clients and the factory that picks one per agent from config."""

from typing import assert_never

from idea_generator.config import AgentConfig
from idea_generator.llm.base import LLMClient, LLMError, LLMResult, Usage
from idea_generator.llm.claude_sdk import ClaudeSDKClient

__all__ = [
    "ClaudeSDKClient",
    "LLMClient",
    "LLMError",
    "LLMResult",
    "Usage",
    "create_client",
]


def create_client(cfg: AgentConfig) -> LLMClient:
    """Build the client for one agent. The only place that knows every provider."""
    match cfg.provider:
        case "claude_sdk":
            return ClaudeSDKClient(
                model=cfg.model, effort=cfg.effort, max_turns=cfg.max_turns
            )
        case _:
            # Pyright reports an error here if a provider in config has no case
            assert_never(cfg.provider)
