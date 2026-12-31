"""AI agent runner for Agentra.

Runs a non-blocking heartbeat loop on the main thread and executes
role-specific LLM tasks on a background daemon worker thread.

CLI Usage:
    python agents/agent.py "Support Bot"
"""

from __future__ import annotations

import os
import random
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import psutil
import requests
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)

DEFAULT_AGENT_NAME = "Support Bot"
DEFAULT_MONITOR_URL = "http://127.0.0.1:8000"
DEFAULT_BEAT_EVERY = 5.0
DEFAULT_TASK_EVERY = 120.0
DEFAULT_RETRY_AFTER_FAIL = 30.0
DEFAULT_LLM_PROVIDER = "mock"
DEFAULT_LLM_MODEL = "openai/gpt-oss-20b"
DEFAULT_MOCK_DELAY = 1.0
DEFAULT_MOCK_FAIL_RATE = 0.05

HEARTBEAT_TIMEOUT_SECONDS = 3.0
LLM_TIMEOUT_SECONDS = 15.0
DEFAULT_LLM_MAX_TOKENS = 1024
MAX_ERROR_LENGTH = 200

PROVIDER_URLS: dict[str, str] = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
}

AGENT_PROMPTS: dict[str, str] = {
    "Support Bot": (
        "Reply in 2 sentences to a customer whose order arrived late and damaged."
    ),
    "Data Analyzer": (
        "Describe the sales trend 120, 135, 128, 160, 172 in 2 sentences."
    ),
    "Code Helper": (
        "Review this Python function in 2 sentences: def avg(x): return sum(x)/len(x)"
    ),
}

MOCK_REPLIES: dict[str, str] = {
    "Support Bot": (
        "I am very sorry your order arrived late and damaged. "
        "We are sending a free replacement today and issuing a shipping refund."
    ),
    "Data Analyzer": (
        "Sales grew overall from 120 to 172 (+43.3%), with only a minor dip at step 3. "
        "Momentum accelerated strongly in the final two periods."
    ),
    "Code Helper": (
        "The function computes the arithmetic mean concisely, but it will raise "
        "ZeroDivisionError on an empty sequence. Guard against `len(x) == 0` or validate "
        "non-empty input before dividing."
    ),
}


class LLMCallError(RuntimeError):
    """Raised when an LLM request fails with a mapped short error message."""


def _read_float_env(name: str, default: float) -> float:
    """Read a float environment variable, falling back to default if unset or invalid."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _read_str_env(name: str, default: str) -> str:
    """Read a stripped string environment variable, falling back to default if blank."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip()


def _read_int_env(name: str, default: int) -> int:
    """Read a positive integer environment variable, falling back to default if invalid."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def truncate_error(message: str, max_len: int = MAX_ERROR_LENGTH) -> str:
    """Normalize whitespace and cap an error message to max_len characters."""
    cleaned = " ".join(message.strip().split())
    if not cleaned:
        return "Unknown error"
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3] + "..."


def get_prompt_for_agent(agent_name: str) -> str:
    """Return the role-specific 2-sentence prompt for a seeded agent name."""
    if agent_name in AGENT_PROMPTS:
        return AGENT_PROMPTS[agent_name]
    return f"Provide a brief 2-sentence operational update as {agent_name}."


def read_system_metrics() -> tuple[float, float]:
    """Return clamped system-wide (cpu_percent, memory_percent) from psutil."""
    cpu = float(psutil.cpu_percent())
    memory = float(psutil.virtual_memory().percent)
    cpu_clamped = round(max(0.0, min(100.0, cpu)), 1)
    memory_clamped = round(max(0.0, min(100.0, memory)), 1)
    return cpu_clamped, memory_clamped


def call_mock_llm(
    agent_name: str,
    stop_event: threading.Event | None = None,
    delay: float | None = None,
    fail_rate: float | None = None,
) -> str:
    """Simulate an LLM call locally without network access."""
    mock_delay = (
        max(0.0, delay)
        if delay is not None
        else max(0.0, _read_float_env("MOCK_DELAY", DEFAULT_MOCK_DELAY))
    )
    mock_fail_rate = (
        fail_rate
        if fail_rate is not None
        else _read_float_env("MOCK_FAIL_RATE", DEFAULT_MOCK_FAIL_RATE)
    )

    if mock_delay > 0:
        if stop_event is not None:
            if stop_event.wait(mock_delay):
                return ""
        else:
            threading.Event().wait(mock_delay)

    if mock_fail_rate >= 1.0 or (mock_fail_rate > 0.0 and random.random() < mock_fail_rate):
        raise LLMCallError("Simulated model API timeout")

    return MOCK_REPLIES.get(
        agent_name,
        f"{agent_name} completed its scheduled task cleanly. All checks look normal.",
    )


def call_openai_compatible_llm(
    provider: str,
    prompt: str,
    api_key: str,
    model: str,
    timeout: float = LLM_TIMEOUT_SECONDS,
) -> str:
    """Call an OpenAI-compatible chat completions endpoint and map HTTP/network errors."""
    url = PROVIDER_URLS.get(provider)
    if url is None:
        raise LLMCallError(truncate_error(f"Unsupported LLM_PROVIDER: {provider}"))

    max_tokens = _read_int_env("LLM_MAX_TOKENS", DEFAULT_LLM_MAX_TOKENS)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, object] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    if provider == "groq" and "gpt-oss" in model.lower():
        payload["reasoning_effort"] = "low"

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.Timeout as exc:
        raise LLMCallError("API timeout") from exc
    except requests.exceptions.ConnectionError as exc:
        raise LLMCallError("Cannot reach the API") from exc
    except requests.exceptions.RequestException as exc:
        safe_msg = str(exc).replace(api_key, "***") if api_key else str(exc)
        raise LLMCallError(truncate_error(safe_msg)) from exc

    if response.status_code == 401:
        raise LLMCallError("Invalid API key (401)")
    if response.status_code == 429:
        raise LLMCallError("Rate limit reached (429)")

    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 401:
            raise LLMCallError("Invalid API key (401)") from exc
        if status_code == 429:
            raise LLMCallError("Rate limit reached (429)") from exc
        safe_msg = str(exc).replace(api_key, "***") if api_key else str(exc)
        raise LLMCallError(truncate_error(safe_msg)) from exc

    try:
        data = response.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMCallError("Invalid API response format") from exc

    if not isinstance(content, str) or not content.strip():
        finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        if finish_reason == "length":
            raise LLMCallError("Empty response from API (token limit)")
        raise LLMCallError("Empty response from API")

    return " ".join(content.strip().split())


def call_llm(agent_name: str, stop_event: threading.Event | None = None) -> str:
    """Run one AI task using the configured LLM_PROVIDER."""
    provider = _read_str_env("LLM_PROVIDER", DEFAULT_LLM_PROVIDER).lower()
    if provider == "mock":
        return call_mock_llm(agent_name, stop_event=stop_event)

    prompt = get_prompt_for_agent(agent_name)
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = _read_str_env("LLM_MODEL", DEFAULT_LLM_MODEL)
    return call_openai_compatible_llm(
        provider=provider,
        prompt=prompt,
        api_key=api_key,
        model=model,
        timeout=LLM_TIMEOUT_SECONDS,
    )


class AgentRunner:
    """Coordinates non-blocking heartbeats with a background LLM worker thread."""

    def __init__(
        self,
        agent_name: str,
        *,
        monitor_url: str | None = None,
        beat_every: float | None = None,
        task_every: float | None = None,
        retry_after_fail: float | None = None,
        stop_event: threading.Event | None = None,
        llm_fn: Callable[[str], str] | None = None,
        metrics_fn: Callable[[], tuple[float, float]] | None = None,
    ) -> None:
        """Initialize the runner state, intervals, and thread synchronization lock."""
        self.agent_name = agent_name
        raw_url = (
            monitor_url
            if monitor_url is not None
            else _read_str_env("MONITOR_URL", DEFAULT_MONITOR_URL)
        )
        self.monitor_url = raw_url.rstrip("/")
        self.beat_every = (
            beat_every
            if beat_every is not None
            else _read_float_env("BEAT_EVERY", DEFAULT_BEAT_EVERY)
        )
        self.task_every = (
            task_every
            if task_every is not None
            else _read_float_env("TASK_EVERY", DEFAULT_TASK_EVERY)
        )
        self.retry_after_fail = (
            retry_after_fail
            if retry_after_fail is not None
            else _read_float_env("RETRY_AFTER_FAIL", DEFAULT_RETRY_AFTER_FAIL)
        )
        self.stop_event = stop_event if stop_event is not None else threading.Event()
        self._llm_fn = llm_fn
        self._metrics_fn = metrics_fn
        self._error_lock = threading.Lock()
        self._last_error: str | None = None

    def get_error(self) -> str | None:
        """Return the latest cached LLM error message (or None when healthy)."""
        with self._error_lock:
            return self._last_error

    def set_error(self, error: str | None) -> None:
        """Store or clear the latest LLM error message under the lock."""
        with self._error_lock:
            self._last_error = error

    def build_heartbeat_payload(self) -> dict[str, object]:
        """Build the POST /heartbeat JSON payload from psutil and cached error state."""
        cpu, memory = (
            self._metrics_fn() if self._metrics_fn is not None else read_system_metrics()
        )
        error = self.get_error()
        return {
            "name": self.agent_name,
            "status": "error" if error is not None else "ok",
            "error": error,
            "cpu": cpu,
            "memory": memory,
        }

    def send_heartbeat(self) -> bool:
        """Send one non-blocking heartbeat; ignore connection/request errors."""
        payload = self.build_heartbeat_payload()
        try:
            requests.post(
                f"{self.monitor_url}/heartbeat",
                json=payload,
                timeout=HEARTBEAT_TIMEOUT_SECONDS,
            )
            return True
        except (requests.RequestException, OSError):
            return False

    def run_llm_once(self) -> bool:
        """Execute one AI task, updating the cached error and printing the outcome."""
        try:
            if self._llm_fn is not None:
                answer = self._llm_fn(self.agent_name)
            else:
                answer = call_llm(self.agent_name, stop_event=self.stop_event)
        except (LLMCallError, requests.RequestException, ValueError, RuntimeError, OSError) as exc:
            if self.stop_event.is_set():
                return False
            short_err = truncate_error(str(exc), MAX_ERROR_LENGTH)
            self.set_error(short_err)
            print(f"[{self.agent_name}] FAULT: {short_err}", flush=True)
            return False

        if self.stop_event.is_set():
            return True

        self.set_error(None)
        print(f"[{self.agent_name}] AI answer: {answer}", flush=True)
        return True

    def worker_loop(self) -> None:
        """Run AI calls immediately on startup, then wait TASK_EVERY or RETRY_AFTER_FAIL."""
        while not self.stop_event.is_set():
            succeeded = self.run_llm_once()
            if self.stop_event.is_set():
                break
            wait_seconds = self.task_every if succeeded else self.retry_after_fail
            if wait_seconds > 0 and self.stop_event.wait(wait_seconds):
                break

    def start_worker(self) -> threading.Thread:
        """Start the background daemon worker thread for AI calls."""
        worker = threading.Thread(
            target=self.worker_loop,
            name=f"{self.agent_name}-worker",
            daemon=True,
        )
        worker.start()
        return worker

    def run(self) -> int:
        """Prime psutil, launch the worker thread, and loop heartbeats until stopped."""
        psutil.cpu_percent()
        self.start_worker()
        try:
            while not self.stop_event.is_set():
                self.send_heartbeat()
                if self.beat_every > 0 and self.stop_event.wait(self.beat_every):
                    break
        except KeyboardInterrupt:
            self.stop_event.set()
        return 0


def parse_agent_name(argv: list[str] | None = None) -> str:
    """Parse the agent name from CLI arguments, defaulting to Support Bot."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0].strip():
        return args[0].strip()
    return DEFAULT_AGENT_NAME


def main(argv: list[str] | None = None) -> int:
    """Entry point for running an Agentra agent from the command line."""
    agent_name = parse_agent_name(argv)
    provider = _read_str_env("LLM_PROVIDER", DEFAULT_LLM_PROVIDER).lower()
    runner = AgentRunner(agent_name)
    print(
        f"[{agent_name}] Starting (provider={provider}, "
        f"beat={runner.beat_every}s, task={runner.task_every}s, "
        f"retry={runner.retry_after_fail}s)",
        flush=True,
    )
    exit_code = runner.run()
    print(f"[{agent_name}] Stopped cleanly.", flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
