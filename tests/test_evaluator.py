import asyncio

import pytest

from idea_generator.agents.evaluator import Criterion, EvaluatorAgent, load_criteria
from idea_generator.config import PROJECT_ROOT
from tests.conftest import make_result

MODULE = "idea_generator.agents.evaluator"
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


def run_evaluate(idea):
    agent = EvaluatorAgent(system_prompt="sys", criteria=CRITERIA)
    return asyncio.run(
        agent.evaluate(
            generator_prompt="p", idea_id=1, idea=idea, challenges=["too slow"]
        )
    )


def test_evaluate_success(fake_query, idea):
    fake_query(MODULE, make_result(evaluation()))
    response = run_evaluate(idea)

    assert response["success"]
    assert response["result"]["idea_id"] == 1
    assert response["result"]["criteria"]["demand"]["score"] == 7
    assert response["result"]["overall"]["score"] == 6


@pytest.mark.parametrize("score", [0, 11])
def test_evaluate_rejects_out_of_range_score(fake_query, idea, score):
    fake_query(MODULE, make_result(evaluation(demand=score)))
    assert not run_evaluate(idea)["success"]


def test_evaluate_error_result(fake_query, idea):
    fake_query(MODULE, make_result(None, is_error=True))
    assert not run_evaluate(idea)["success"]
