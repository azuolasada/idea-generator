import pytest
from pydantic import ValidationError

from idea_generator.config import (
    CONFIG_PATH,
    DATABASE_URL_ENV,
    PROJECT_ROOT,
    database_url,
    load_config,
)

AGENT = """
system_prompt = "prompts/system/x.md"
model = ""
effort = ""
"""


def write_config(tmp_path, run_extra: str = "", n_ideas: int = 3):
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
[run]
prompt = "prompts/p.md"
n_ideas = {n_ideas}
n_against = 2
criteria = "/abs/criteria.toml"
{run_extra}

[agents.generator]
{AGENT}
[agents.challenger]
{AGENT}
[agents.evaluator]
{AGENT}
"""
    )
    return path


def test_project_config_loads():
    config = load_config(CONFIG_PATH)
    assert config.run.n_ideas >= 1


def test_paths_resolved_and_empty_strings_become_none(tmp_path):
    config = load_config(write_config(tmp_path))

    assert config.run.prompt == PROJECT_ROOT / "prompts/p.md"
    assert str(config.run.criteria) == "/abs/criteria.toml"
    assert config.agents.generator.model is None
    assert config.agents.generator.effort is None
    assert config.logging.mode == "prod"


def test_unknown_key_rejected(tmp_path):
    with pytest.raises(ValidationError):
        load_config(write_config(tmp_path, run_extra="n_idea = 5"))


def test_provider_defaults_to_claude_sdk(tmp_path):
    config = load_config(write_config(tmp_path))
    assert config.agents.generator.provider == "claude_sdk"


def test_unknown_provider_rejected(tmp_path):
    path = write_config(tmp_path)
    path.write_text(
        path.read_text().replace(
            "[agents.generator]\n", '[agents.generator]\nprovider = "nope"\n'
        )
    )
    with pytest.raises(ValidationError):
        load_config(path)


def test_database_url_from_env(monkeypatch):
    monkeypatch.setenv(DATABASE_URL_ENV, "postgresql+psycopg://u:p@h:5432/d")
    assert database_url() == "postgresql+psycopg://u:p@h:5432/d"


@pytest.mark.parametrize("value", [None, ""])
def test_database_url_missing_raises(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(DATABASE_URL_ENV, raising=False)
    else:
        monkeypatch.setenv(DATABASE_URL_ENV, value)
    with pytest.raises(RuntimeError, match=DATABASE_URL_ENV):
        database_url()


def test_project_defaults_to_prompt_file_name(tmp_path):
    config = load_config(write_config(tmp_path))  # prompt = "prompts/p.md"
    assert config.run.project == "p"


def test_project_is_stripped(tmp_path):
    path = write_config(tmp_path, run_extra='project = "  Lithuania ideas  "')
    assert load_config(path).run.project == "Lithuania ideas"


@pytest.mark.parametrize("value", ["", "   ", "x" * 101])
def test_invalid_project_rejected(tmp_path, value):
    with pytest.raises(ValidationError):
        load_config(write_config(tmp_path, run_extra=f'project = "{value}"'))


def test_n_ideas_must_be_positive(tmp_path):
    with pytest.raises(ValidationError):
        load_config(write_config(tmp_path, n_ideas=0))


def test_n_iterations_defaults_to_one(tmp_path):
    assert load_config(write_config(tmp_path)).run.n_iterations == 1


def test_n_iterations_is_read(tmp_path):
    path = write_config(tmp_path, run_extra="n_iterations = 5")
    assert load_config(path).run.n_iterations == 5


def test_n_iterations_must_be_positive(tmp_path):
    with pytest.raises(ValidationError):
        load_config(write_config(tmp_path, run_extra="n_iterations = 0"))
