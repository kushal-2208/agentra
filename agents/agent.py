r"""Placeholder AI agent runner script (full implementation owned by Member 2).

CLI Convention:
    Run using the backend virtual environment Python interpreter with the exact
    seeded agent name as the first argument:
        .\backend\venv\Scripts\python.exe agents\agent.py "Support Bot"
    Supported seeded names: "Support Bot", "Data Analyzer", "Code Helper".

Runtime Behavior (for Member 2 implementation):
    1. Load environment variables from the project root `.env` using an explicit
       Path(__file__).resolve() path so the script works from any working folder.
    2. Non-Blocking Main Heartbeat Loop: send POST http://127.0.0.1:8000/heartbeat
       every BEAT_EVERY seconds (default 5) with a 3-second HTTP timeout and
       CPU % / memory % from psutil:
       {"name": agent_name, "status": "ok"|"error", "cpu": float, "memory": float, "error": str|None}
       The heartbeat loop MUST NEVER be blocked by AI/LLM calls (gap stays < ~8s,
       safely below the backend's 15s HEARTBEAT_TIMEOUT).
    3. Separate Worker Thread for LLM Calls: run the LLM prompt (15s timeout) in a
       background worker thread every TASK_EVERY seconds (default 120) via
       LLM_PROVIDER ("mock", "groq", or "gemini" OpenAI-compatible endpoint).
       LLM_PROVIDER=mock uses no network or API key and supports optional
       MOCK_FAIL_RATE=0.05 and MOCK_DELAY=1 (seconds) overrides.
    4. Failure & Retry Rule:
       - Remember the result of the most recent AI call.
       - While that latest call failed (e.g. 401, 429, 15s timeout, or simulated
         mock failure), EVERY 5-second heartbeat sends status="error" with that same
         error message, and the worker retries after RETRY_AFTER_FAIL=30 seconds.
       - Once the next AI call succeeds, resume sending status="ok" on every
         5-second heartbeat (triggering backend auto-recovery to "active") and
         return to the normal TASK_EVERY=120s interval.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


def main() -> int:
    """Read agent name from CLI arguments, print placeholder notice, and exit."""
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print('Usage: python agents/agent.py "<Agent Name>"')
        return 1

    agent_name = sys.argv[1].strip()
    provider = os.getenv("LLM_PROVIDER", "mock")
    print(
        f"[{agent_name}] placeholder: real agent logic is built by Member 2 "
        f"(LLM_PROVIDER={provider})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
