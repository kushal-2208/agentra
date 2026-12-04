"""Configuration loader and constants for the Agentra backend."""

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


def get_database_url(use_test: bool = False) -> str:
    """Return DATABASE_URL or TEST_DATABASE_URL from root .env, failing clearly if unset."""
    var_name = "TEST_DATABASE_URL" if use_test else "DATABASE_URL"
    raw_url = os.getenv(var_name, "").strip()
    if not raw_url:
        raise RuntimeError(
            f"Missing required environment variable: {var_name}. "
            f"Please set {var_name} in the root .env file."
        )
    if raw_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw_url[len("postgresql://"):]
    if raw_url.startswith("postgres://"):
        return "postgresql+psycopg://" + raw_url[len("postgres://"):]
    return raw_url


def mask_database_url(raw_url: str) -> str:
    """Return the database connection URL with its password hidden."""
    return make_url(raw_url).render_as_string(hide_password=True)


DATABASE_URL = get_database_url(use_test=False)

AGENT_SCRIPT_PATH = ROOT_DIR / "agents" / "agent.py"

HEARTBEAT_TIMEOUT = int(os.getenv("HEARTBEAT_TIMEOUT", "15"))
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "5"))
CHECKER_ENABLED = os.getenv("CHECKER_ENABLED", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
STOP_IGNORE_SECONDS = 10
WS_SEND_TIMEOUT = float(os.getenv("WS_SEND_TIMEOUT", "2.0"))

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
