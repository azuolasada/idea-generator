"""ClaudeSDKClient and the client factory, with the SDK's `query` replaced by fakes."""

import asyncio

import pytest
from claude_agent_sdk import ClaudeSDKError

from idea_generator.config import CONFIG_PATH, load_config
from idea_generator.llm import (
    ClaudeSDKClient,
    LLMError,
    LLMResult,
    Usage,
    create_client,
)
from tests.conftest import make_result

SCHEMA = {"type": "object", "properties": {"x": {"type": "string"}}}


def complete(client: ClaudeSDKClient | None = None) -> LLMResult:
    client = client or ClaudeSDKClient()
    return asyncio.run(client.complete("sys", "prompt", SCHEMA))


def model_usage(
    input: int, output: int, cache_read: int, cache_write: int, cost: float
) -> dict:
    return {
        "inputTokens": input,
        "outputTokens": output,
        "cacheReadInputTokens": cache_read,
        "cacheCreationInputTokens": cache_write,
        "webSearchRequests": 0,
        "costUSD": cost,
        "contextWindow": 200_000,
        "maxOutputTokens": 32_000,
    }


def test_complete_returns_output(fake_query):
    fake_query(make_result({"x": "y"}))
    assert complete().output == {"x": "y"}


def test_usage_sums_tokens_over_models_and_picks_costliest(fake_query):
    fake_query(
        make_result(
            {"x": "y"},
            total_cost_usd=0.05,
            model_usage={
                "claude-haiku-5-5": model_usage(10, 5, 1, 2, cost=0.01),
                "claude-sonnet-5-5": model_usage(100, 50, 10, 20, cost=0.04),
            },
        )
    )

    assert complete().usage == Usage(
        provider="claude_sdk",
        model="claude-sonnet-5-5",
        cost_usd=0.05,
        input_tokens=110,
        output_tokens=55,
        cache_read_tokens=11,
        cache_write_tokens=22,
        duration_ms=1,
        num_turns=1,
    )


def test_usage_falls_back_to_call_level_usage(fake_query):
    fake_query(
        make_result(
            {"x": "y"},
            total_cost_usd=0.02,
            usage={
                "input_tokens": 7,
                "output_tokens": 3,
                "cache_read_input_tokens": 1,
                "cache_creation_input_tokens": 2,
            },
        )
    )

    usage = complete(ClaudeSDKClient(model="configured")).usage
    assert usage.model == "configured"
    assert (usage.input_tokens, usage.output_tokens) == (7, 3)
    assert (usage.cache_read_tokens, usage.cache_write_tokens) == (1, 2)
    assert usage.cost_usd == 0.02


def test_failed_call_still_reports_usage(fake_query):
    fake_query(make_result(None, is_error=True, total_cost_usd=0.03))
    with pytest.raises(LLMError) as exc:
        complete()
    assert exc.value.usage is not None
    assert exc.value.usage.cost_usd == 0.03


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
    with pytest.raises(LLMError) as exc:
        complete()
    # Usage is known only when a result came back
    assert (exc.value.usage is not None) == bool(messages)


def test_complete_raises_on_non_object_json(fake_query):
    msg = make_result({"x": "y"})
    msg.result = "[1, 2]"
    fake_query(msg)
    with pytest.raises(LLMError, match="JSON object"):
        complete()


def test_sdk_error_becomes_llm_error(fake_query):
    fake_query(raises=ClaudeSDKError("cli crashed"))
    with pytest.raises(LLMError, match="cli crashed") as exc:
        complete()
    assert exc.value.usage is None


def test_create_client_from_project_config():
    cfg = load_config(CONFIG_PATH).agents.generator
    client = create_client(cfg)

    assert isinstance(client, ClaudeSDKClient)
    assert client.model == cfg.model
    assert client.effort == cfg.effort
    assert client.max_turns == cfg.max_turns
