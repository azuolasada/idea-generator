"""Logging for the app and its dependencies, via structlog on top of stdlib logging.

Two modes:
  prod  - JSON lines; our info+ and dependencies' warning+ (for monitoring).
  debug - readable colored console; everything, including Claude CLI stderr.

Our code logs with `structlog.get_logger(__name__)`. Dependencies use stdlib
`logging`; their records go through the same handler and renderer.
"""

import logging
import os
import sys
from typing import Literal, cast, get_args

import structlog
from structlog.typing import Processor

LogMode = Literal["prod", "debug"]
LOG_MODE_ENV = "LOG_MODE"

# Third-party loggers, as (prod level, debug level). Setting a parent covers children.
_THIRD_PARTY: dict[str, tuple[int, int]] = {
    "claude_agent_sdk": (logging.WARNING, logging.DEBUG),
    "mcp": (logging.WARNING, logging.WARNING),
    "httpx2": (logging.WARNING, logging.WARNING),
    "httpcore2": (logging.WARNING, logging.WARNING),
    "anyio": (logging.WARNING, logging.WARNING),
    "asyncio": (logging.WARNING, logging.WARNING),
}

# Our own loggers, and every logger not listed above.
_APP = "idea_generator"
_APP_LEVELS = (logging.INFO, logging.DEBUG)
_ROOT_LEVELS = (logging.WARNING, logging.INFO)


def resolve_mode(config_mode: LogMode) -> LogMode:
    """The LOG_MODE env var, if set, overrides the mode from config.toml."""
    env_mode = os.environ.get(LOG_MODE_ENV, "").strip().lower()
    if not env_mode:
        return config_mode
    if env_mode not in get_args(LogMode):
        raise ValueError(
            f"{LOG_MODE_ENV}={env_mode!r} is invalid; use one of {get_args(LogMode)}"
        )
    return cast(LogMode, env_mode)


def setup_logging(mode: LogMode) -> None:
    debug = mode == "debug"
    idx = 1 if debug else 0

    # Run on every record: from structlog and from stdlib (dependencies).
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.ExtraAdder(),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    if debug:
        shared.append(
            structlog.processors.CallsiteParameterAdder(
                {
                    structlog.processors.CallsiteParameter.FILENAME,
                    structlog.processors.CallsiteParameter.LINENO,
                    structlog.processors.CallsiteParameter.FUNC_NAME,
                }
            )
        )

    renderer: list[Processor] = (
        [structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())]
        if debug
        else [
            # Structured tracebacks, without local variables (noisy, may hold prompts)
            structlog.processors.ExceptionRenderer(
                structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
            ),
            structlog.processors.JSONRenderer(),
        ]
    )

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                *renderer,
            ],
        )
    )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(_ROOT_LEVELS[idx])

    logging.getLogger(_APP).setLevel(_APP_LEVELS[idx])
    for name, levels in _THIRD_PARTY.items():
        logging.getLogger(name).setLevel(levels[idx])

    logging.captureWarnings(True)
