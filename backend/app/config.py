"""Configuration loader and constants for the Agentra backend."""

import os
from pathlib import Path
from dotenv import load_dotenv

# Resolve paths relative to this file so commands work from any working folder.
APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
ROOT_DIR = BACKEND_DIR.parent

ENV_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)

DB_PATH = BACKEND_DIR / "agentra.db"
DATABASE_URL = f"sqlite:///{DB_PATH.as_posix()}"

AGENT_SCRIPT_PATH = ROOT_DIR / "agents" / "agent.py"

HEARTBEAT_TIMEOUT = int(os.getenv("HEARTBEAT_TIMEOUT", "15"))
CHECK_INTERVAL = 5
STOP_IGNORE_SECONDS = 10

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
