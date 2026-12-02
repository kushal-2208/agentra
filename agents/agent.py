r"""Placeholder AI agent runner script (full implementation owned by Member 2).

CLI Convention:
    Run using the backend virtual environment Python interpreter with the exact
    seeded agent name as the first argument:
        .\backend\venv\Scripts\python.exe agents\agent.py "Support Bot"
    Supported seeded names: "Support Bot", "Data Analyzer", "Code Helper".

Runtime Behavior (for Member 2 implementation):
    1. Load environment variables from the project root `.env` using an explicit
       Path(__file__).resolve() path so the script works from any working folder.
    2. Send a POST http://127.0.0.1:8000/heartbeat request every 5 seconds with
       CPU % and memory % collected via psutil:
       {"name": agent_name, "status": "ok"|"error", "cpu": float, "memory": float, "error": str|None}
    3. Run a small LLM task every TASK_EVERY seconds (default 120) using
       LLM_PROVIDER ("mock", "groq", or "gemini"). LLM_PROVIDER=mock must work
       without an API key or network request.
    4. Decision-1 Failure & Retry Rule:
       - Remember the result of the most recent LLM call.
       - While that latest LLM result is a failure (e.g. 401, 429, timeout, or
         simulated mock failure), EVERY 5-second heartbeat sends status="error"
         with that same error message, and the agent retries the LLM call after
         30 seconds instead of waiting TASK_EVERY (120 seconds).
       - Once the next LLM call succeeds, resume sending status="ok" on every
         5-second heartbeat (triggering backend auto-recovery to "active") and
         return to the normal TASK_EVERY interval.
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
