"""Tests for the Telegram alert notifier and its integration with status transitions."""

import logging
from typing import Any

import pytest
import requests
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, notifier
from app.models import Agent, Alert, StatusHistory
from scripts import send_telegram_test

FAKE_TOKEN = "123456:FAKE_TELEGRAM_TOKEN_XYZ"
FAKE_CHAT_ID = "987654321"
FAKE_URL = f"https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage"


class _FakeResponse:
    """Minimal fake requests.Response for notifier unit tests."""

    def __init__(
        self,
        status_code: int = 200,
        json_data: Any = None,
        json_error: Exception | None = None,
        text: str = "sensitive response body",
    ) -> None:
        self.status_code = status_code
        self._json_data = {"ok": True} if json_data is None else json_data
        self._json_error = json_error
        self.text = text

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._json_data


@pytest.mark.parametrize(
    ("token", "chat_id"),
    [
        ("", FAKE_CHAT_ID),
        (FAKE_TOKEN, ""),
        ("", ""),
        ("   ", FAKE_CHAT_ID),
        (FAKE_TOKEN, "   "),
    ],
)
def test_empty_credentials_make_no_network_call(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    token: str,
    chat_id: str,
) -> None:
    """When TELEGRAM_TOKEN or TELEGRAM_CHAT_ID is empty, do nothing silently."""
    calls: list[dict[str, Any]] = []

    def _fake_post(*args: Any, **kwargs: Any) -> _FakeResponse:
        calls.append({"args": args, "kwargs": kwargs})
        return _FakeResponse()

    monkeypatch.setattr(config, "TELEGRAM_TOKEN", token)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", chat_id)
    monkeypatch.setattr(requests, "post", _fake_post)

    with caplog.at_level(logging.WARNING, logger="agentra.notifier"):
        notifier.send_telegram_alert("Support Bot FAULT: heartbeat lost")

    assert calls == []
    assert caplog.records == []


def test_sends_expected_url_payload_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valid config posts plain text with prefix, chat_id, no parse_mode, and timeout=5."""
    captured: list[dict[str, Any]] = []

    def _fake_post(url: str, **kwargs: Any) -> _FakeResponse:
        captured.append({"url": url, "kwargs": kwargs})
        return _FakeResponse(status_code=200, json_data={"ok": True})

    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)
    monkeypatch.setattr(requests, "post", _fake_post)

    notifier.send_telegram_alert("Support Bot FAULT: heartbeat lost")

    assert len(captured) == 1
    assert captured[0]["url"] == FAKE_URL
    assert captured[0]["kwargs"]["timeout"] == 5
    payload = captured[0]["kwargs"]["json"]
    assert payload["chat_id"] == FAKE_CHAT_ID
    assert payload["text"] == "Agentra alert:\nSupport Bot FAULT: heartbeat lost"
    assert "parse_mode" not in payload


def test_very_long_text_is_truncated_to_telegram_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Messages exceeding 4096 characters are truncated safely."""
    captured_texts: list[str] = []

    def _fake_post(url: str, **kwargs: Any) -> _FakeResponse:
        captured_texts.append(kwargs["json"]["text"])
        return _FakeResponse(status_code=200, json_data={"ok": True})

    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)
    monkeypatch.setattr(requests, "post", _fake_post)

    notifier.send_telegram_alert("A" * 5000)

    assert len(captured_texts) == 1
    sent_text = captured_texts[0]
    assert sent_text.startswith("Agentra alert:\n")
    assert len(sent_text) == 4096
    assert sent_text.endswith("...")


@pytest.mark.parametrize(
    "failure_mode",
    [
        "timeout",
        "connection_error",
        "request_exception",
        "unexpected_exception",
        "http_error",
        "invalid_json",
        "non_dict_json",
        "api_ok_false",
    ],
)
def test_errors_never_raise_and_logs_never_leak_secrets(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure_mode: str,
) -> None:
    """All error types log one short warning without token, bot URL, chat id, or body."""
    secret_body = f"bad chat {FAKE_CHAT_ID} at {FAKE_URL}"

    def _fake_post(url: str, **kwargs: Any) -> _FakeResponse:
        if failure_mode == "timeout":
            raise requests.exceptions.Timeout(f"Timed out posting to {FAKE_URL} for {FAKE_CHAT_ID}")
        if failure_mode == "connection_error":
            raise requests.exceptions.ConnectionError(f"Failed connecting to {FAKE_URL}")
        if failure_mode == "request_exception":
            raise requests.exceptions.RequestException(f"Request error on {FAKE_URL}")
        if failure_mode == "unexpected_exception":
            raise RuntimeError(f"Boom calling {FAKE_URL} chat={FAKE_CHAT_ID}")
        if failure_mode == "http_error":
            return _FakeResponse(status_code=400, text=secret_body)
        if failure_mode == "invalid_json":
            return _FakeResponse(
                status_code=200,
                json_error=ValueError(f"Invalid JSON near {FAKE_URL}"),
                text=secret_body,
            )
        if failure_mode == "non_dict_json":
            return _FakeResponse(status_code=200, json_data=["not", "a", "dict"], text=secret_body)
        return _FakeResponse(
            status_code=200,
            json_data={"ok": False, "description": secret_body},
            text=secret_body,
        )

    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)
    monkeypatch.setattr(requests, "post", _fake_post)

    with caplog.at_level(logging.WARNING, logger="agentra.notifier"):
        notifier.send_telegram_alert("Support Bot FAULT: rate limit")

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    warning_text = caplog.text
    assert FAKE_TOKEN not in warning_text
    assert FAKE_URL not in warning_text
    assert "api.telegram.org" not in warning_text
    assert FAKE_CHAT_ID not in warning_text
    assert secret_body not in warning_text


def test_status_calls_notifier_once_and_failure_keeps_db_unchanged(
    client: TestClient,
    db_engine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fault transition calls notifier once; a failing notifier does not alter DB state."""
    calls: list[str] = []

    def _failing_post(url: str, **kwargs: Any) -> _FakeResponse:
        calls.append(kwargs["json"]["text"])
        raise requests.exceptions.Timeout(f"Timed out calling {url}")

    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)
    monkeypatch.setattr(requests, "post", _failing_post)

    # Initial ok heartbeat -> active (no alert, no Telegram call).
    res_ok = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    assert res_ok.status_code == 200
    assert calls == []

    # First error heartbeat -> fault (1 alert, 1 Telegram call, even though Telegram fails).
    res_err1 = client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 50.0,
            "memory": 60.0,
            "error": "simulated failure",
        },
    )
    assert res_err1.status_code == 200
    assert res_err1.json() == {"status": "fault"}
    assert calls == ["Agentra alert:\nSupport Bot FAULT: simulated failure"]

    # Repeated error heartbeat while already in fault -> no duplicate alert or Telegram call.
    res_err2 = client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 55.0,
            "memory": 65.0,
            "error": "still failing",
        },
    )
    assert res_err2.status_code == 200
    assert res_err2.json() == {"status": "fault"}
    assert len(calls) == 1

    # Verify DB status, alert, and history are completely intact despite notifier failure.
    with Session(db_engine) as session:
        agent = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        alerts = session.exec(select(Alert).where(Alert.agent_id == agent.id)).all()
        history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == agent.id)
            .order_by(StatusHistory.id)
        ).all()

    assert agent.status == "fault"
    assert agent.error_count == 1
    assert len(alerts) == 1
    assert alerts[0].message == "Support Bot FAULT: simulated failure"
    assert [row.status for row in history] == ["inactive", "active", "fault"]
    assert history[0].ended_at is not None
    assert history[1].ended_at is not None
    assert history[2].ended_at is None


def test_send_telegram_test_script_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test script prints only 'Sent' or a short failure reason with no secrets."""
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)
    monkeypatch.setattr(
        requests,
        "post",
        lambda url, **kwargs: _FakeResponse(status_code=200, json_data={"ok": True}),
    )

    assert send_telegram_test.main() == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "Sent"
    assert captured.err == ""

    def _boom_post(url: str, **kwargs: Any) -> _FakeResponse:
        raise requests.exceptions.ConnectionError(f"cannot reach {FAKE_URL} chat={FAKE_CHAT_ID}")

    monkeypatch.setattr(requests, "post", _boom_post)
    assert send_telegram_test.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Failed: connection error" in captured.err
    assert FAKE_TOKEN not in captured.err
    assert FAKE_CHAT_ID not in captured.err


def test_default_test_setup_fault_alert_makes_no_network_call(
    client: TestClient,
    db_engine: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Default test setup clears Telegram credentials and never calls api.telegram.org."""
    assert config.TELEGRAM_TOKEN == ""
    assert config.TELEGRAM_CHAT_ID == ""

    with caplog.at_level(logging.WARNING, logger="agentra.notifier"):
        res = client.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "error",
                "cpu": 40.0,
                "memory": 50.0,
                "error": "default isolation check",
            },
        )

    assert res.status_code == 200
    assert res.json() == {"status": "fault"}
    assert caplog.records == []

    with Session(db_engine) as session:
        alerts = session.exec(select(Alert)).all()
    assert len(alerts) == 1
    assert alerts[0].message == "Support Bot FAULT: default isolation check"


def test_telegram_network_guard_blocks_unmocked_requests_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Safety guard in conftest fails if a test hits api.telegram.org without mocking."""
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", FAKE_CHAT_ID)

    with pytest.raises(pytest.fail.Exception, match="Blocked real Telegram API call"):
        requests.post(FAKE_URL, json={"chat_id": FAKE_CHAT_ID, "text": "hi"}, timeout=5)

