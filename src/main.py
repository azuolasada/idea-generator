import asyncio
import sys
from uuid import uuid4

import structlog

from idea_generator.config import load_config
from idea_generator.db.session import create_tables, make_engine
from idea_generator.logging_setup import resolve_mode, setup_logging
from idea_generator.manager import start_generation

log = structlog.get_logger("idea_generator.main")


async def main():
    # Settings (prompt, idea counts, agents, max turns, paths, log mode) live in config.toml
    config = load_config()
    prompt = config.run.read_prompt()
    setup_logging(resolve_mode(config.logging.mode))
    # Every log line of this run carries the same run_id
    structlog.contextvars.bind_contextvars(run_id=uuid4().hex[:8])

    try:
        # First run creates the tables; later runs find them and change nothing
        create_tables(make_engine())
        await start_generation(generation_prompt=prompt, config=config)
    except Exception:
        log.exception("run_failed")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
