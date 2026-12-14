import asyncio
import sys

import structlog
from sqlalchemy.orm import Session

from idea_generator.agents.evaluator import load_criteria
from idea_generator.config import load_config
from idea_generator.db.recorder import RunRecorder
from idea_generator.db.session import create_tables, make_engine
from idea_generator.logging_setup import resolve_mode, setup_logging
from idea_generator.manager import start_generation

log = structlog.get_logger("idea_generator.main")


async def main():
    # Settings (prompt, idea counts, agents, max turns, paths, log mode) live in config.toml
    config = load_config()
    prompt = config.run.read_prompt()
    setup_logging(resolve_mode(config.logging.mode))

    try:
        # Criteria first, so a broken setup fails before the DB or any API call
        criteria = load_criteria(config.run.criteria)

        engine = make_engine()
        # First run creates the tables; later runs find them and change nothing
        create_tables(engine)
        with Session(engine) as session:
            recorder = RunRecorder.start(session, prompt, config, criteria)
            # Every log line of this run carries the run's id, as stored in the DB
            structlog.contextvars.bind_contextvars(run_id=recorder.run.id.hex[:8])
            log.info("run_created", project=config.run.project)
            await start_generation(prompt, config, criteria, recorder)
    except Exception:
        log.exception("run_failed")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
