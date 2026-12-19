"""Verify the configured LLM provider with a single call via agents/agent.py."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents import agent as agent_module


def _redact_secret(text: str, api_key: str) -> str:
    """Mask the configured API key if it appears anywhere in text."""
    if api_key:
        return text.replace(api_key, "***")
    return text


def main() -> int:
    """Load root .env, run one call_llm() check, and print a safe summary."""
    load_dotenv(dotenv_path=ROOT_DIR / ".env")

    provider = agent_module._read_str_env(
        "LLM_PROVIDER", agent_module.DEFAULT_LLM_PROVIDER
    ).lower()
    model = agent_module._read_str_env("LLM_MODEL", agent_module.DEFAULT_LLM_MODEL)
    api_key = os.getenv("LLM_API_KEY", "").strip()

    if provider == "mock":
        print("Note: LLM_PROVIDER is 'mock' — no real AI API call is made.")

    started_at = time.monotonic()
    try:
        answer = agent_module.call_llm(agent_module.DEFAULT_AGENT_NAME)
    except (
        agent_module.LLMCallError,
        requests.RequestException,
        ValueError,
        RuntimeError,
        OSError,
    ) as exc:
        safe_error = agent_module.truncate_error(_redact_secret(str(exc), api_key))
        print(f"FAILED: {safe_error}")
        return 1

    elapsed = time.monotonic() - started_at
    preview = _redact_secret(answer, api_key)[:80]

    print(f"Provider: {provider}")
    print(f"Model: {model}")
    print(f"Elapsed: {elapsed:.2f}s")
    print(f"Answer (first 80 chars): {preview}")
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
