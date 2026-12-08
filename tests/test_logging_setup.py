import pytest

from idea_generator.logging_setup import LOG_MODE_ENV, resolve_mode


def test_config_mode_used_when_env_unset(monkeypatch):
    monkeypatch.delenv(LOG_MODE_ENV, raising=False)
    assert resolve_mode("prod") == "prod"


def test_env_overrides_config(monkeypatch):
    monkeypatch.setenv(LOG_MODE_ENV, " DEBUG ")
    assert resolve_mode("prod") == "debug"


def test_invalid_env_rejected(monkeypatch):
    monkeypatch.setenv(LOG_MODE_ENV, "verbose")
    with pytest.raises(ValueError):
        resolve_mode("prod")
