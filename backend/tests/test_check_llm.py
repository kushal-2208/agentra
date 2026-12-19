"""Unit tests for backend/scripts/check_llm.py (no real network, no real API calls)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import check_llm

from agents import agent as agent_module


def test_check_llm_success_never_prints_key(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Real-provider success prints summary + OK, truncates to 80 chars, and hides the key."""
    secret_key = "super-secret-key-12345"
    long_answer = "A" * 95 + "TAIL_SHOULD_BE_TRUNCATED"

    monkeypatch.setattr(check_llm, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_API_KEY", secret_key)
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        assert url == agent_module.PROVIDER_URLS["groq"]
        assert headers["Authorization"] == f"Bearer {secret_key}"
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"choices": [{"message": {"content": long_answer}}]}
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    exit_code = check_llm.main()
    captured = capsys.readouterr()
    combined = captured.out + captured.err

    assert exit_code == 0
    assert secret_key not in combined
    assert "Authorization" not in combined
    assert "Provider: groq" in captured.out
    assert "Model: openai/gpt-oss-20b" in captured.out
    assert "Elapsed:" in captured.out
    assert "A" * 80 in captured.out
    assert "TAIL_SHOULD_BE_TRUNCATED" not in combined
    assert "OK" in captured.out
    assert "Note:" not in combined


@pytest.mark.parametrize(
    ("status_code", "side_effect", "expected_fragment"),
    [
        (401, None, "FAILED: Invalid API key (401)"),
        (
            None,
            requests.exceptions.RequestException("bad request for key super-secret-key-12345"),
            "FAILED: bad request for key ***",
        ),
    ],
)
def test_check_llm_failure_prints_failed_and_exits_one(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status_code: int | None,
    side_effect: Exception | None,
    expected_fragment: str,
) -> None:
    """Provider failures print FAILED: <short reason>, exit 1, and never leak the key."""
    secret_key = "super-secret-key-12345"

    monkeypatch.setattr(check_llm, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_API_KEY", secret_key)
    monkeypatch.setenv("LLM_MODEL", "gemini-2.5-flash")

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> MagicMock:
        assert url == agent_module.PROVIDER_URLS["gemini"]
        if side_effect is not None:
            raise side_effect
        resp = MagicMock()
        resp.status_code = status_code
        return resp

    monkeypatch.setattr(agent_module.requests, "post", fake_post)

    exit_code = check_llm.main()
    captured = capsys.readouterr()
    combined = captured.out + captured.err

    assert exit_code == 1
    assert secret_key not in combined
    assert "Authorization" not in combined
    assert expected_fragment in captured.out
    assert "\nOK\n" not in f"\n{captured.out}\n"


def test_check_llm_mock_provider_prints_note(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Mock provider prints a clear no-real-call note and exits 0 without network."""
    monkeypatch.setattr(check_llm, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("MOCK_DELAY", "0")
    monkeypatch.setenv("MOCK_FAIL_RATE", "0")

    def fail_if_called(*args, **kwargs) -> None:
        raise AssertionError("requests.post must not be called in mock mode")

    monkeypatch.setattr(agent_module.requests, "post", fail_if_called)

    exit_code = check_llm.main()
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "mock" in captured.out.lower()
    assert "no real" in captured.out.lower()
    assert "Provider: mock" in captured.out
    assert "OK" in captured.out
