"""Tests for environment-based database configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import (
    DatabaseConfigError,
    _parse_env_file,
    get_settings,
    load_local_env,
    mask_database_url,
)


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATABASE_URL",
        "PGHOST",
        "PGPORT",
        "PGUSER",
        "PGPASSWORD",
        "PGDATABASE",
        "SQL_ECHO",
        "APP_ENV",
    ):
        monkeypatch.delenv(key, raising=False)


def test_get_settings_normalizes_postgresql_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost:5432/pennytrail")

    settings = get_settings(load_env=False)
    assert settings.require_database_url() == (
        "postgresql+psycopg://user:secret@localhost:5432/pennytrail"
    )


def test_get_settings_builds_url_from_pg_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("PGHOST", "localhost")
    monkeypatch.setenv("PGPORT", "5432")
    monkeypatch.setenv("PGUSER", "pg_user")
    monkeypatch.setenv("PGPASSWORD", "p@ss:word")
    monkeypatch.setenv("PGDATABASE", "pennytrail")

    settings = get_settings(load_env=False)
    assert settings.require_database_url() == (
        "postgresql+psycopg://pg_user:p%40ss%3Aword@localhost:5432/pennytrail"
    )


def test_require_database_url_rejects_missing_config(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    settings = get_settings(load_env=False)
    with pytest.raises(DatabaseConfigError, match="not configured"):
        settings.require_database_url()


def test_require_database_url_rejects_placeholder_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres:your_postgres_password@localhost:5432/pennytrail",
    )
    settings = get_settings(load_env=False)
    with pytest.raises(DatabaseConfigError, match="placeholder"):
        settings.require_database_url()


def test_mask_database_url_hides_credentials() -> None:
    masked = mask_database_url("postgresql+psycopg://alice:supersecret@localhost:5432/pennytrail")
    assert "supersecret" not in masked
    assert "alice" not in masked
    assert masked == "postgresql+psycopg://***:***@localhost:5432/pennytrail"


def test_load_local_env_does_not_override_existing_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_db_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n"
        "APP_ENV=staging\n"
        'PGHOST="127.0.0.1"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("APP_ENV", "production")

    assert _parse_env_file(env_file) == {"APP_ENV": "staging", "PGHOST": "127.0.0.1"}
    load_local_env(extra_paths=(env_file,))
    assert get_settings(load_env=False).app_env == "production"
