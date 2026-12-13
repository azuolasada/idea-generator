"""Postgres engine and table creation."""

import structlog
from sqlalchemy import Engine, create_engine

from idea_generator.config import database_url
from idea_generator.db.models import Base

log = structlog.get_logger(__name__)


def make_engine(url: str | None = None) -> Engine:
    """Engine for `url`, or for DATABASE_URL from the environment."""
    return create_engine(url or database_url())


def create_tables(engine: Engine) -> None:
    """Create missing tables. Existing tables are left as they are.

    Runs at every app start: on the first run it creates everything, and after
    that it does nothing.
    """
    Base.metadata.create_all(engine)
    log.debug("tables_ready", tables=sorted(Base.metadata.tables))
