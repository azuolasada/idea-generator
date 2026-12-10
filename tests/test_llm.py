"""ClaudeSDKClient and the client factory, with the SDK's `query` replaced by fakes."""

import asyncio

import pytest
from claude_agent_sdk import ClaudeSDKError

from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.llm import ClaudeSDKClient, LLMError, create_client
from tests.conftest import make_result

SCHEMA = {"type": "object", "properties": {"x": {"type": "string"}}}


def complete(client: ClaudeSDKClient | None = None) -> dict:
    client = client or ClaudeSDKClient()
    return asyncio.run(client.complete("sys", "prompt", SCHEMA))


def test_complete_returns_output(fake_query):
    fake_query(make_result({"x": "y"}))
    assert complete() == {"x": "y"}


def test_complete_passes_settings_to_sdk(monkeypatch):
    seen = {}

    async def _query(prompt, options):
        seen.update(prompt=prompt, options=options)
        yield make_result({"x": "y"})

    monkeypatch.setattr("idea_generator.llm.claude_sdk.query", _query)
    complete(ClaudeSDKClient(model="m", effort="low", max_turns=3))

    options = seen["options"]
    assert seen["prompt"] == "prompt"
    assert options.system_prompt == "sys"
    assert options.output_format == {"type": "json_schema", "schema": SCHEMA}
    assert options.allowed_tools == []
    assert (options.model, options.effort, options.max_turns) == ("m", "low", 3)


@pytest.mark.parametrize(
    "messages",
    [
        pytest.param((make_result(None, is_error=True),), id="error_result"),
        pytest.param((make_result(None),), id="no_structured_output"),
        pytest.param((), id="no_result_message"),
    ],
)
def test_complete_raises_llm_error(fake_query, messages):
    fake_query(*messages)
    with pytest.raises(LLMError):
        complete()


def test_complete_raises_on_non_object_json(fake_query):
    msg = make_result({"x": "y"})
    msg.result = "[1, 2]"
    fake_query(msg)
    with pytest.raises(LLMError, match="JSON object"):
        complete()


def test_sdk_error_becomes_llm_error(fake_query):
    fake_query(raises=ClaudeSDKError("cli crashed"))
    with pytest.raises(LLMError, match="cli crashed"):
        complete()


def test_create_client_from_project_config():
    cfg = load_config(CONFIG_PATH).agents.generator
    client = create_client(cfg)

    assert isinstance(client, ClaudeSDKClient)
    assert client.model == cfg.model
    assert client.effort == cfg.effort
    assert client.max_turns == cfg.max_turns
