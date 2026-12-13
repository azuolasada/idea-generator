import asyncio

import pytest

from idea_generator.agents.evaluator import Criterion, EvaluatorAgent, load_criteria
from idea_generator.config import PROJECT_ROOT
from idea_generator.llm import LLMError, Usage
from tests.conftest import FAKE_USAGE, FakeClient

CRITERIA = (Criterion("demand", "m", "lo", "hi"), Criterion("cost", "m", "lo", "hi"))


def criterion_block(name: str) -> str:
    return f'[[criteria]]\nname = "{name}"\nmeaning = "m"\nlow = "l"\nhigh = "h"\n'


def test_load_project_criteria():
    criteria = load_criteria(PROJECT_ROOT / "prompts/eval_business.toml")
    assert criteria and all(isinstance(c, Criterion) for c in criteria)


@pytest.mark.parametrize(
    "content",
    [
        "",  # no criteria
        criterion_block("demand") + criterion_block("demand"),  # duplicate
        criterion_block("bad name"),  # not an identifier
        criterion_block("_private"),  # leading underscore
    ],
)
def test_load_criteria_rejects_invalid(tmp_path, content):
    path = tmp_path / "criteria.toml"
    path.write_text(content)
    with pytest.raises(ValueError):
        load_criteria(path)


def evaluation(demand: int = 7, overall: int = 6) -> dict:
    return {
        "criteria": {
            "demand": {"reason": "r", "score": demand},
            "cost": {"reason": "r", "score": 5},
        },
        "overall": {"reason": "r", "score": overall},
        "summary": "ok",
    }


def run_evaluate(client, idea):
    agent = EvaluatorAgent(client, system_prompt="sys", criteria=CRITERIA)
    return asyncio.run(
        agent.evaluate(
            generator_prompt="p", idea_id=1, idea=idea, challenges=["too slow"]
        )
    )


def test_evaluate_success(idea):
    client = FakeClient(evaluation())
    response = run_evaluate(client, idea)

    assert response["success"]
    assert response["result"]["idea_id"] == 1
    assert response["result"]["criteria"]["demand"]["score"] == 7
    assert response["result"]["overall"]["score"] == 6
    assert response["usage"] == FAKE_USAGE

    [call] = client.calls
    assert set(call["schema"]["$defs"]["Criteria"]["required"]) == {"demand", "cost"}
    assert "too slow" in call["prompt"]
    assert '<criterion name="demand">' in call["prompt"]


@pytest.mark.parametrize("score", [0, 11])
def test_evaluate_rejects_out_of_range_score(idea, score):
    response = run_evaluate(FakeClient(evaluation(demand=score)), idea)
    assert not response["success"]
    assert response["usage"] == FAKE_USAGE  # the call itself succeeded and cost money


def test_evaluate_rejects_missing_criterion(idea):
    output = evaluation()
    del output["criteria"]["cost"]
    assert not run_evaluate(FakeClient(output), idea)["success"]


def test_evaluate_llm_error(idea):
    usage = Usage(provider="fake", cost_usd=0.02)
    response = run_evaluate(FakeClient(error=LLMError("boom", usage=usage)), idea)
    assert response == {"success": False, "result": "boom", "usage": usage}
