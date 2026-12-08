import json

import pytest
from claude_agent_sdk import ResultMessage


def make_result(output: dict | None = None, is_error: bool = False) -> ResultMessage:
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
    )


@pytest.fixture
def fake_query(monkeypatch):
    """Patch `query` in an agent module so it yields the given messages."""

    def install(module: str, *messages):
        async def _query(prompt, options):
            for m in messages:
                yield m

        monkeypatch.setattr(f"{module}.query", _query)

    return install


@pytest.fixture
def idea() -> dict:
    return {"idea_id": 1, "title": "Dog walking", "description": "Walk dogs."}
