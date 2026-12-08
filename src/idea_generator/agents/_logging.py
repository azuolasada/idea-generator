"""Logging helpers shared by the agents."""

from typing import Any

import structlog
from claude_agent_sdk import ResultMessage

_cli_log = structlog.get_logger("idea_generator.cli")


def log_cli_stderr(line: str) -> None:
    """Route the Claude CLI subprocess's stderr into logging (visible in debug only)."""
    _cli_log.debug("cli_stderr", line=line.rstrip())


def log_result(log: Any, msg: ResultMessage) -> None:
    """Prod-level summary of one agent call: cost, latency, turns; plus errors."""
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
