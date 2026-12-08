from pathlib import Path

import pandas as pd
import structlog

log = structlog.get_logger(__name__)


def flatten_evaluation(ev: dict) -> dict:
    """Flatten nested scores into {name}_score / {name}_reason columns."""
    row = {}
    for name, s in ev["criteria"].items():
        row[f"{name}_score"] = s["score"]
        row[f"{name}_reason"] = s["reason"]
    row["overall_score"] = ev["overall"]["score"]
    row["overall_reason"] = ev["overall"]["reason"]
    row["summary"] = ev["summary"]
    return row


def build_results(
    ideas: list[dict],
    challenges: dict[int, list[str] | None],
    evaluations: dict[int, dict | None],
) -> pd.DataFrame:
    """One row per idea, best first. Ideas without an evaluation come last."""
    rows = []
    for idea in ideas:
        idea_id = idea["idea_id"]
        row = {**idea, "challenges": challenges.get(idea_id)}
        evaluation = evaluations.get(idea_id)
        if evaluation is not None:
            row.update(flatten_evaluation(evaluation))
        rows.append(row)

    df = pd.DataFrame(rows)
    if "overall_score" in df.columns:
        df = df.sort_values("overall_score", ascending=False, na_position="last")
    return df.reset_index(drop=True)


def save_results(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    log.info("results_saved", rows=len(df), path=str(path))
