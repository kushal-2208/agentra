"""Unit tests for agents/agent.py (no real network, no real API calls, no database)."""

import itertools
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents import agent as agent_module


def test_slow_ai_call_does_not_delay_heartbeats(monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow LLM call on the worker thread must not delay main-thread heartbeats."""
    stop_event = threading.Event()
    heartbeat_times: list[float] = []
    ai_started = threading.Event()

    def fake_post(url: str, json: dict, timeout: float) -> MagicMock:
        heartbeat_times.append(time.monotonic())
        if len(heartbeat_times) >= 5:
            stop_event.set()
        resp = MagicMock()
        resp.status_code = 200
        return resp

    def slow_llm(agent_name: str) -> str:
        ai_started.set()
        # Simulate a slow AI call (~0.4s) while heartbeats fire every 0.04s.
        stop_event.wait(0.4)
        return "Slow answer"

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    runner = agent_module.AgentRunner(
        "Support Bot",
        beat_every=0.04,
        task_every=1.0,
        retry_after_fail=1.0,
        stop_event=stop_event,
        llm_fn=slow_llm,
        metrics_fn=lambda: (10.0, 25.0),
    )

    started_at = time.monotonic()
    exit_code = runner.run()
    elapsed = time.monotonic() - started_at

    assert exit_code == 0
    assert ai_started.is_set()
    assert len(heartbeat_times) >= 5
    # 5 heartbeats at 0.04s intervals should complete well before the 0.4s AI delay.
    assert elapsed < 0.35
    gaps = [b - a for a, b in itertools.pairwise(heartbeat_times)]
    assert all(gap < 0.15 for gap in gaps)


def test_failed_call_marks_heartbeats_error_until_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every heartbeat sends status='error' after a failure until a later call succeeds."""
    stop_event = threading.Event()
    payloads: list[dict] = []
    allow_success = threading.Event()
    call_count = 0

    def fake_post(url: str, json: dict, timeout: float) -> MagicMock:
        payloads.append(json)
        if json["status"] == "error" and sum(p["status"] == "error" for p in payloads) >= 2:
            allow_success.set()
        if allow_success.is_set() and json["status"] == "ok" and len(payloads) >= 5:
            stop_event.set()
        resp = MagicMock()
        resp.status_code = 200
        return resp

    def flaky_llm(agent_name: str) -> str:
        nonlocal call_count
        call_count += 1
        if not allow_success.is_set():
            raise agent_module.LLMCallError("Rate limit reached (429)")
        return "Recovered answer"

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    runner = agent_module.AgentRunner(
        "Data Analyzer",
        beat_every=0.03,
        task_every=0.04,
        retry_after_fail=0.04,
        stop_event=stop_event,
        llm_fn=flaky_llm,
        metrics_fn=lambda: (12.5, 44.0),
    )

    runner.run()

    statuses = [p["status"] for p in payloads]
    assert "error" in statuses
    first_error_idx = statuses.index("error")
    # Every payload while failing carries status="error" and the stored error message.
    error_indices = [i for i, p in enumerate(payloads) if p["status"] == "error"]
    assert len(error_indices) >= 2
    for idx in error_indices:
        assert payloads[idx]["error"] == "Rate limit reached (429)"
    # After recovery, status returns to "ok" with error=None.
    last_error_idx = error_indices[-1]
    assert last_error_idx >= first_error_idx
    assert any(p["status"] == "ok" and p["error"] is None for p in payloads[last_error_idx + 1 :])


def test_retry_timing_uses_retry_after_fail_and_task_every() -> None:
    """Worker thread waits RETRY_AFTER_FAIL after failure and TASK_EVERY after success."""
    stop_event = threading.Event()
    wait_calls: list[float] = []
    outcomes = iter([False, True])

    class RecordingEvent:
        def __init__(self, inner: threading.Event) -> None:
            self._inner = inner

        def is_set(self) -> bool:
            return self._inner.is_set()

        def set(self) -> None:
            self._inner.set()

        def wait(self, timeout: float | None = None) -> bool:
            if timeout is not None:
                wait_calls.append(timeout)
            if len(wait_calls) >= 2:
                self._inner.set()
                return True
            return False

    recording_stop = RecordingEvent(stop_event)

    def scripted_llm(agent_name: str) -> str:
        if next(outcomes):
            return "Healthy response"
        raise agent_module.LLMCallError("API timeout")

    runner = agent_module.AgentRunner(
        "Code Helper",
        task_every=120.0,
        retry_after_fail=30.0,
        stop_event=recording_stop,  # type: ignore[arg-type]
        llm_fn=scripted_llm,
    )
    runner.worker_loop()

    assert wait_calls == [30.0, 120.0]


@pytest.mark.parametrize(
    ("side_effect", "status_code", "expected_message"),
    [
        (requests.exceptions.Timeout("timed out"), None, "API timeout"),
        (requests.exceptions.ConnectionError("dns failed"), None, "Cannot reach the API"),
        (None, 401, "Invalid API key (401)"),
        (None, 429, "Rate limit reached (429)"),
    ],
)
def test_error_mapping_for_provider_failures(
    monkeypatch: pytest.MonkeyPatch,
    side_effect: Exception | None,
    status_code: int | None,
    expected_message: str,
) -> None:
    """Timeout, connection error, 401, and 429 map to the exact short messages."""
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "secret-test-key-should-never-appear")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        assert url == agent_module.PROVIDER_URLS["groq"]
        assert headers["Authorization"] == "Bearer secret-test-key-should-never-appear"
        assert json["max_tokens"] == 1024
        assert json["reasoning_effort"] == "low"
        assert timeout == 15.0
        if side_effect is not None:
            raise side_effect
        resp = MagicMock()
        resp.status_code = status_code
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    with pytest.raises(agent_module.LLMCallError) as exc_info:
        agent_module.call_llm("Support Bot")

    assert str(exc_info.value) == expected_message
    assert "secret-test-key-should-never-appear" not in str(exc_info.value)


def test_other_http_error_uses_raise_for_status_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-401/429 HTTP errors propagate the raise_for_status error message (<= 200 chars)."""
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "gem-key")

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        assert url == agent_module.PROVIDER_URLS["gemini"]
        resp = MagicMock()
        resp.status_code = 500
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
            "500 Server Error: Internal Server Error for url: https://example.test",
            response=resp,
        )
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    with pytest.raises(agent_module.LLMCallError) as exc_info:
        agent_module.call_llm("Code Helper")

    assert "500 Server Error" in str(exc_info.value)
    assert len(str(exc_info.value)) <= 200


def test_mock_mode_fail_rate_zero_and_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock provider succeeds deterministically at rate=0 and fails at rate=1."""
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("MOCK_DELAY", "0")

    monkeypatch.setenv("MOCK_FAIL_RATE", "0")
    for name in ("Support Bot", "Data Analyzer", "Code Helper"):
        reply = agent_module.call_llm(name)
        assert isinstance(reply, str) and len(reply) > 0

    monkeypatch.setenv("MOCK_FAIL_RATE", "1")
    with pytest.raises(agent_module.LLMCallError) as exc_info:
        agent_module.call_llm("Support Bot")
    assert str(exc_info.value) == "Simulated model API timeout"


def test_cpu_and_memory_values_are_between_0_and_100() -> None:
    """System metrics from psutil and heartbeat payload stay within [0, 100]."""
    agent_module.psutil.cpu_percent()
    cpu, memory = agent_module.read_system_metrics()
    assert 0.0 <= cpu <= 100.0
    assert 0.0 <= memory <= 100.0

    runner = agent_module.AgentRunner("Support Bot")
    payload = runner.build_heartbeat_payload()
    assert payload["name"] == "Support Bot"
    assert payload["status"] == "ok"
    assert payload["error"] is None
    assert 0.0 <= float(payload["cpu"]) <= 100.0
    assert 0.0 <= float(payload["memory"]) <= 100.0


def test_heartbeat_ignores_unreachable_backend_and_worker_is_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unreachable backend does not crash heartbeats, and worker thread is daemon."""
    def failing_post(*args, **kwargs) -> None:
        raise requests.exceptions.ConnectionError("Connection refused")

    monkeypatch.setattr(agent_module.requests, "post", failing_post)

    stop_event = threading.Event()
    runner = agent_module.AgentRunner(
        "Support Bot",
        beat_every=0.05,
        task_every=1.0,
        stop_event=stop_event,
        llm_fn=lambda name: "ok",
    )
    assert runner.send_heartbeat() is False

    worker = runner.start_worker()
    assert worker.daemon is True
    stop_event.set()
    worker.join(timeout=1.0)


def test_cli_name_default_and_keyboard_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI defaults to Support Bot and Ctrl+C stops runner cleanly without traceback."""
    assert agent_module.parse_agent_name([]) == "Support Bot"
    assert agent_module.parse_agent_name(["  Data Analyzer  "]) == "Data Analyzer"

    stop_event = threading.Event()
    runner = agent_module.AgentRunner(
        "Support Bot",
        beat_every=0.05,
        task_every=1.0,
        stop_event=stop_event,
        llm_fn=lambda name: "ok",
    )

    def raise_interrupt() -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "send_heartbeat", raise_interrupt)
    assert runner.run() == 0
    assert stop_event.is_set()


@pytest.mark.parametrize(
    ("env_value", "expected_max_tokens"),
    [
        (None, 1024),
        ("2048", 2048),
        ("not-a-number", 1024),
        ("0", 1024),
    ],
)
def test_llm_max_tokens_default_and_override(
    monkeypatch: pytest.MonkeyPatch,
    env_value: str | None,
    expected_max_tokens: int,
) -> None:
    """Request payload uses default max_tokens=1024 or valid LLM_MAX_TOKENS override."""
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    if env_value is None:
        monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    else:
        monkeypatch.setenv("LLM_MAX_TOKENS", env_value)

    captured_payload: dict = {}

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        captured_payload.update(json)
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{"message": {"content": "Hello world"}, "finish_reason": "stop"}]
        }
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    reply = agent_module.call_llm("Support Bot")
    assert reply == "Hello world"
    assert captured_payload["max_tokens"] == expected_max_tokens


@pytest.mark.parametrize(
    ("provider", "model", "expect_reasoning_effort"),
    [
        ("groq", "openai/gpt-oss-20b", True),
        ("groq", "llama-3.3-70b-versatile", False),
        ("gemini", "gemini-2.5-flash", False),
        ("gemini", "openai/gpt-oss-20b", False),
    ],
)
def test_reasoning_effort_sent_only_for_groq_gpt_oss(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    expect_reasoning_effort: bool,
) -> None:
    """reasoning_effort='low' is sent only for groq provider with gpt-oss models."""
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", model)

    captured_payload: dict = {}

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        captured_payload.update(json)
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{"message": {"content": "Ok"}, "finish_reason": "stop"}]
        }
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    agent_module.call_llm("Support Bot")
    if expect_reasoning_effort:
        assert captured_payload.get("reasoning_effort") == "low"
    else:
        assert "reasoning_effort" not in captured_payload


@pytest.mark.parametrize(
    ("choice", "expected_error"),
    [
        (
            {"message": {"content": ""}, "finish_reason": "length"},
            "Empty response from API (token limit)",
        ),
        (
            {"message": {"content": "   "}, "finish_reason": "stop"},
            "Empty response from API",
        ),
        (
            {"message": {"content": ""}},
            "Empty response from API",
        ),
    ],
)
def test_empty_response_error_message_includes_token_limit_on_length(
    monkeypatch: pytest.MonkeyPatch,
    choice: dict,
    expected_error: str,
) -> None:
    """Empty replies report token limit when finish_reason=='length', else generic message."""
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"choices": [choice]}
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    with pytest.raises(agent_module.LLMCallError) as exc_info:
        agent_module.call_llm("Support Bot")

    assert str(exc_info.value) == expected_error
