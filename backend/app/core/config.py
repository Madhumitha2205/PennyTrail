"""Environment-based configuration for PennyTrail backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = Path(__file__).resolve().parents[2]
PLACEHOLDER_PASSWORDS = {"your_postgres_password", "changeme", "password"}


class DatabaseConfigError(RuntimeError):
    """Raised when required database configuration is missing or invalid."""


def _parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without mutating existing env vars."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def load_local_env(extra_paths: tuple[Path, ...] | None = None) -> None:
    """Load variables from local .env files if not already set in the environment."""
    candidates = extra_paths or (REPO_ROOT / ".env", BACKEND_DIR / ".env")
    for env_path in candidates:
        for key, value in _parse_env_file(env_path).items():
            os.environ.setdefault(key, value)


def _normalize_postgres_url(database_url: str) -> str:
    """Ensure PostgreSQL URLs explicitly select the psycopg driver."""
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url[len("postgres://") :]
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://") :]
    return database_url


def _build_url_from_pg_env() -> str | None:
    """Construct a PostgreSQL SQLAlchemy URL from PG* environment variables."""
    host = os.getenv("PGHOST")
    port = os.getenv("PGPORT", "5432")
    user = os.getenv("PGUSER")
    password = os.getenv("PGPASSWORD")
    database = os.getenv("PGDATABASE")

    if not all([host, user, password, database]):
        return None

    encoded_user = quote_plus(user)
    encoded_password = quote_plus(password)
    return f"postgresql+psycopg://{encoded_user}:{encoded_password}@{host}:{port}/{database}"


def mask_database_url(database_url: str) -> str:
    """Return a credential-free representation of a database URL for safe diagnostics."""
    parts = urlsplit(database_url)
    if "@" not in parts.netloc:
        return database_url
    _, host_port = parts.netloc.rsplit("@", 1)
    safe_netloc = f"***:***@{host_port}"
    return urlunsplit((parts.scheme, safe_netloc, parts.path, parts.query, parts.fragment))


DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


def _parse_cors_origins(raw_value: str | None) -> tuple[str, ...]:
    """Parse comma-separated CORS origins from environment configuration."""
    if not raw_value:
        return DEFAULT_CORS_ORIGINS
    origins = tuple(origin.strip() for origin in raw_value.split(",") if origin.strip())
    return origins or DEFAULT_CORS_ORIGINS


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    app_env: str
    database_url: str | None
    sql_echo: bool
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    def require_database_url(self) -> str:
        """Return a configured database URL or raise a safe, actionable error."""
        if not self.database_url:
            raise DatabaseConfigError(
                "Database connection is not configured. Set DATABASE_URL (or PGHOST, PGPORT, "
                "PGUSER, PGPASSWORD, PGDATABASE) in your environment or untracked .env file "
                "(see .env.example)."
            )

        parsed = urlsplit(self.database_url)
        if parsed.password in PLACEHOLDER_PASSWORDS:
            raise DatabaseConfigError(
                "DATABASE_URL appears to contain a placeholder password. Update your local "
                "untracked .env file or environment variable with your actual PostgreSQL credentials."
            )
        return self.database_url


def get_settings(*, load_env: bool = True) -> Settings:
    """Read application settings from environment variables."""
    if load_env:
        load_local_env()

    raw_url = os.getenv("DATABASE_URL")
    if raw_url:
        database_url: str | None = _normalize_postgres_url(raw_url.strip())
    else:
        database_url = _build_url_from_pg_env()

    sql_echo = os.getenv("SQL_ECHO", "false").strip().lower() in {"1", "true", "yes"}
    app_env = os.getenv("APP_ENV", "development").strip() or "development"
    cors_origins = _parse_cors_origins(os.getenv("CORS_ORIGINS"))
    return Settings(
        app_env=app_env,
        database_url=database_url,
        sql_echo=sql_echo,
        cors_origins=cors_origins,
    )


@lru_cache(maxsize=1)
def get_cached_settings() -> Settings:
    """Return cached Settings for runtime application usage."""
    return get_settings(load_env=True)
