import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.toml"
DATABASE_URL_ENV = "DATABASE_URL"


def _resolve(path: Path) -> Path:
    """Make relative paths relative to the project root, not the working dir."""
    return path if path.is_absolute() else PROJECT_ROOT / path


def _empty_to_none(v: str | None) -> str | None:
    return v or None


class _Strict(BaseModel):
    # Reject unknown keys, so a typo in config.toml fails instead of being ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)


class AgentConfig(_Strict):
    provider: Literal["claude_sdk"] = "claude_sdk"
    system_prompt: Path
    max_turns: int = Field(default=5, ge=1)
    model: str | None = None
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None

    _resolve_prompt = field_validator("system_prompt")(_resolve)
    _empty_model = field_validator("model", "effort", mode="before")(_empty_to_none)

    def read_system_prompt(self) -> str:
        return self.system_prompt.read_text(encoding="utf-8")


class AgentsConfig(_Strict):
    generator: AgentConfig
    challenger: AgentConfig
    evaluator: AgentConfig


class RunConfig(_Strict):
    prompt: Path
    # The idea list this run adds to; runs of one project share their ideas
    project: str = Field(min_length=1, max_length=100)
    n_ideas: int = Field(ge=1)
    n_against: int = Field(ge=1)
    n_iterations: int = Field(default=1, ge=1)
    criteria: Path

    _resolve_paths = field_validator("prompt", "criteria")(_resolve)

    @model_validator(mode="before")
    @classmethod
    def _default_project(cls, data: Any) -> Any:
        """Strip `project`; when it's not set, use the prompt file name.

        "prompts/generation/mock.md" -> "mock"
        """
        if not isinstance(data, dict):
            return data
        project = data.get("project")
        if project is None and data.get("prompt"):
            project = Path(data["prompt"]).stem
        if isinstance(project, str):
            project = project.strip()
        return {**data, "project": project}

    def read_prompt(self) -> str:
        return self.prompt.read_text(encoding="utf-8")


class LoggingConfig(_Strict):
    mode: Literal["prod", "debug"] = "prod"


class Config(_Strict):
    run: RunConfig
    agents: AgentsConfig
    logging: LoggingConfig = LoggingConfig()


def database_url() -> str:
    """Database connection string, from the environment (it contains a secret).

    On this machine it comes from .env (`uv run --env-file .env ...`);
    in docker compose the app service sets it.
    """
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        raise RuntimeError(
            f"{DATABASE_URL_ENV} is not set. Add it to .env and run with "
            f"`uv run --env-file .env ...`, or start the app with docker compose."
        )
    return url


def load_config(path: Path = CONFIG_PATH) -> Config:
    with path.open("rb") as f:
        return Config.model_validate(tomllib.load(f))
