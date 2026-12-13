import json
import os
import uuid

import pytest
from claude_agent_sdk import ResultMessage
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from idea_generator.config import DATABASE_URL_ENV
from idea_generator.db.session import create_tables
from idea_generator.llm import LLMResult, Usage


def make_result(
    output: dict | None = None,
    is_error: bool = False,
    total_cost_usd: float | None = None,
    model_usage: dict | None = None,
    usage: dict | None = None,
) -> ResultMessage:
    """A ResultMessage, as the agents receive it from `query`."""
    return ResultMessage(
        subtype="error" if is_error else "success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="test",
        structured_output=output,
        result=json.dumps(output) if output is not None else None,
        total_cost_usd=total_cost_usd,
        model_usage=model_usage,
        usage=usage,
    )


FAKE_USAGE = Usage(provider="fake", model="fake-model", cost_usd=0.01)


@pytest.fixture
def fake_query(monkeypatch):
    """Patch `query` in the Claude SDK client so it yields the given messages."""

    def install(*messages, raises: Exception | None = None):
        async def _query(prompt, options):
            for m in messages:
                yield m
            if raises is not None:
                raise raises

        monkeypatch.setattr("idea_generator.llm.claude_sdk.query", _query)

    return install


class FakeClient:
    """An LLMClient that returns `output` with FAKE_USAGE (or raises `error`)
    and records calls."""

    def __init__(self, output: dict | None = None, error: Exception | None = None):
        self.output = output
        self.error = error
        self.calls: list[dict] = []

    async def complete(
        self, system_prompt: str, prompt: str, schema: dict
    ) -> LLMResult:
        self.calls.append(
            {"system_prompt": system_prompt, "prompt": prompt, "schema": schema}
        )
        if self.error is not None:
            raise self.error
        assert self.output is not None
        return LLMResult(output=self.output, usage=FAKE_USAGE)


@pytest.fixture
def idea() -> dict:
    return {"idea_id": 1, "title": "Dog walking", "description": "Walk dogs."}


@pytest.fixture(scope="session")
def engine():
    """Postgres engine inside a throwaway schema, dropped after the test session.

    Needs the compose `db` service running and DATABASE_URL set (`make test`
    loads it from .env). Database tests are skipped when it isn't set.
    """
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        pytest.skip(f"{DATABASE_URL_ENV} not set (run with `uv run --env-file .env`)")

    schema = f"test_{uuid.uuid4().hex[:8]}"
    eng = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    with eng.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        create_tables(eng)
        yield eng
    finally:
        with eng.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        eng.dispose()


@pytest.fixture
def session(engine):
    """A session whose changes are rolled back after each test."""
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        tx.rollback()
