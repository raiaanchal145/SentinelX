"""
S9 STEP 3 -- the startup guards in app/config.py. Each guard is a plain
function taking a Settings instance, so these tests construct one
directly (pydantic-settings' init kwargs outrank env vars/.env, so this
is reliable regardless of what's actually in the environment running
the suite) rather than touching process env vars or reloading the
module -- the real module-level `settings` singleton was already
validated once at import time, with whatever ENV this test run itself
has (normally "dev", which both guards skip entirely).
"""

from __future__ import annotations

import pytest

from app.config import (
    DEFAULT_SECRET_KEY,
    MIN_SECRET_KEY_LENGTH,
    Settings,
    _require_https_frontend_url_in_prod,
    _require_secret_key_in_non_dev,
)


def _settings(**overrides) -> Settings:
    base = {"env": "dev", "secret_key": DEFAULT_SECRET_KEY, "frontend_url": "http://localhost:5173"}
    base.update(overrides)
    return Settings(**base)


# ---------------------------------------------------------------------------
# _require_secret_key_in_non_dev
# ---------------------------------------------------------------------------


def test_dev_env_allows_the_default_secret_key():
    _require_secret_key_in_non_dev(_settings(env="dev", secret_key=DEFAULT_SECRET_KEY))


@pytest.mark.parametrize("env", ["production", "staging", "prod", "Production"])
def test_non_dev_env_refuses_the_default_secret_key(env):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        _require_secret_key_in_non_dev(_settings(env=env, secret_key=DEFAULT_SECRET_KEY))


def test_non_dev_env_refuses_an_empty_secret_key():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        _require_secret_key_in_non_dev(_settings(env="production", secret_key=""))


def test_non_dev_env_refuses_a_short_custom_secret_key():
    """A non-default but still-weak key (shorter than
    MIN_SECRET_KEY_LENGTH) must be refused too -- swapping the
    well-known default for a short guessable string shouldn't satisfy
    the guard."""
    short_key = "x" * (MIN_SECRET_KEY_LENGTH - 1)
    with pytest.raises(RuntimeError, match="32 characters"):
        _require_secret_key_in_non_dev(_settings(env="production", secret_key=short_key))


def test_non_dev_env_accepts_a_real_secret_key():
    real_key = "a" * MIN_SECRET_KEY_LENGTH
    _require_secret_key_in_non_dev(_settings(env="production", secret_key=real_key))


def test_non_dev_env_accepts_a_key_exactly_at_the_minimum_length():
    key = "a" * MIN_SECRET_KEY_LENGTH
    assert len(key) == MIN_SECRET_KEY_LENGTH
    _require_secret_key_in_non_dev(_settings(env="production", secret_key=key))


# ---------------------------------------------------------------------------
# _require_https_frontend_url_in_prod
# ---------------------------------------------------------------------------


def test_dev_env_allows_http_frontend_url():
    _require_https_frontend_url_in_prod(_settings(env="dev", frontend_url="http://localhost:5173"))


def test_staging_env_allows_http_frontend_url():
    """Only ENV=="prod" specifically triggers this guard, per the S9
    prompt's own wording -- a staging environment behind a dev-only
    HTTP tunnel is a judgment call left to whoever runs one."""
    _require_https_frontend_url_in_prod(_settings(env="staging", frontend_url="http://staging.example.com"))


def test_prod_env_refuses_http_frontend_url():
    with pytest.raises(RuntimeError, match="FRONTEND_URL"):
        _require_https_frontend_url_in_prod(_settings(env="prod", frontend_url="http://app.example.com"))


def test_prod_env_accepts_https_frontend_url():
    _require_https_frontend_url_in_prod(_settings(env="prod", frontend_url="https://app.example.com"))
