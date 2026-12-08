from idea_generator.results import build_results, save_results


def evaluation(overall: int) -> dict:
    return {
        "criteria": {"demand": {"reason": "needed", "score": 8}},
        "overall": {"reason": "fine", "score": overall},
        "summary": "s",
    }


IDEAS = [
    {"idea_id": 1, "title": "A", "description": "a"},
    {"idea_id": 2, "title": "B", "description": "b"},
    {"idea_id": 3, "title": "C", "description": "c"},
]


def test_build_results_sorts_best_first_and_unevaluated_last():
    df = build_results(
        IDEAS,
        challenges={1: ["x"], 2: ["y"], 3: None},
        evaluations={1: evaluation(4), 2: evaluation(9), 3: None},
    )

    assert list(df["idea_id"]) == [2, 1, 3]
    assert {"demand_score", "demand_reason", "overall_score", "summary"} <= set(
        df.columns
    )
    assert df.loc[0, "demand_score"] == 8


def test_build_results_without_any_evaluation():
    df = build_results(IDEAS[:1], challenges={1: None}, evaluations={1: None})
    assert len(df) == 1
    assert "overall_score" not in df.columns


def test_save_results_creates_parent_dirs(tmp_path):
    df = build_results(IDEAS[:1], challenges={1: ["x"]}, evaluations={1: evaluation(5)})
    path = tmp_path / "nested" / "out.csv"

    save_results(df, path)

    assert path.exists()
