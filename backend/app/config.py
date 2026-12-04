"""Configuration loader, pool constants, and startup validation for the Agentra backend."""

import math
import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

# Resolve paths relative to this file so commands work from any working folder.
APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
ROOT_DIR = BACKEND_DIR.parent

ENV_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


class SettingsError(RuntimeError):
    """Raised during application startup when required configuration is invalid."""


def _normalize_database_url(raw_url: str) -> str:
    """Ensure SQLAlchemy psycopg dialect prefix for postgresql/postgres URLs."""
    if raw_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw_url[len("postgresql://"):]
    if raw_url.startswith("postgres://"):
        return "postgresql+psycopg://" + raw_url[len("postgres://"):]
    return raw_url


def _read_int_env(name: str, default: int) -> int | str:
    """Parse an integer env var or preserve raw string for startup validation."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return raw.strip()


def _read_float_env(name: str, default: float) -> float | str:
    """Parse a float env var or preserve raw string for startup validation."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return raw.strip()


def _is_finite_number(value: object) -> bool:
    """Return True if value is an int/float (excluding bool) and finite."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def get_database_url(use_test: bool = False) -> str:
    """Return DATABASE_URL or TEST_DATABASE_URL from root .env, failing clearly if unset."""
    var_name = "TEST_DATABASE_URL" if use_test else "DATABASE_URL"
    raw_url = os.getenv(var_name, "").strip()
    if not raw_url:
        raise RuntimeError(
            f"Missing required environment variable: {var_name}. "
            f"Please set {var_name} in the root .env file."
        )
    return _normalize_database_url(raw_url)


def mask_database_url(raw_url: str) -> str:
    """Return the database connection URL with its password hidden."""
    return make_url(raw_url).render_as_string(hide_password=True)


# Read at import time without raising so startup validation can emit clean one-line errors.
DATABASE_URL = _normalize_database_url(os.getenv("DATABASE_URL", "").strip())

AGENT_SCRIPT_PATH = ROOT_DIR / "agents" / "agent.py"

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip() or "INFO"

HEARTBEAT_TIMEOUT = _read_int_env("HEARTBEAT_TIMEOUT", 15)
CHECK_INTERVAL = _read_int_env("CHECK_INTERVAL", 5)
CHECKER_ENABLED = os.getenv("CHECKER_ENABLED", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
STOP_IGNORE_SECONDS = _read_int_env("STOP_IGNORE_SECONDS", 10)
WS_SEND_TIMEOUT = _read_float_env("WS_SEND_TIMEOUT", 2.0)

# PostgreSQL connection pool and timeout settings.
DB_POOL_SIZE = 5
DB_MAX_OVERFLOW = 5
DB_POOL_TIMEOUT = 10
DB_POOL_RECYCLE = 1800
DB_CONNECT_TIMEOUT = 5

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

SEED_AGENTS = [
    {
        "name": "Support Bot",
        "description": "Handles customer support Q&A prompts.",
    },
    {
        "name": "Data Analyzer",
        "description": "Summarizes and analyzes structured metrics.",
    },
    {
        "name": "Code Helper",
        "description": "Assists with code explanation and snippets.",
    },
]


def validate_settings() -> None:
    """Validate runtime settings at startup without ever printing secret values."""
    if not isinstance(DATABASE_URL, str) or not DATABASE_URL.strip():
        raise SettingsError(
            "Invalid setting DATABASE_URL: must be non-empty. "
            "Set DATABASE_URL in the root .env file."
        )

    if not _is_finite_number(CHECK_INTERVAL) or CHECK_INTERVAL < 1:
        raise SettingsError(
            "Invalid setting CHECK_INTERVAL: must be >= 1 (seconds)."
        )

    if (
        not _is_finite_number(HEARTBEAT_TIMEOUT)
        or HEARTBEAT_TIMEOUT < 10
        or HEARTBEAT_TIMEOUT <= CHECK_INTERVAL
    ):
        raise SettingsError(
            "Invalid setting HEARTBEAT_TIMEOUT: must be >= 10 and strictly greater than CHECK_INTERVAL."
        )

    if not _is_finite_number(STOP_IGNORE_SECONDS) or not (0 <= STOP_IGNORE_SECONDS <= 60):
        raise SettingsError(
            "Invalid setting STOP_IGNORE_SECONDS: must be between 0 and 60 (seconds)."
        )

    if not _is_finite_number(WS_SEND_TIMEOUT) or not (0.1 <= WS_SEND_TIMEOUT <= 30.0):
        raise SettingsError(
            "Invalid setting WS_SEND_TIMEOUT: must be between 0.1 and 30 (seconds)."
        )
