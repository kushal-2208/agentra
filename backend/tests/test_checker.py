"""Tests for the Phase 3 heartbeat timeout checker, startup reset, and lifespan."""

import asyncio
import logging
import time
import warnings
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, notifier, status, ws
from app.main import app
from app.models import Agent, Alert, StatusHistory, utc_now


def _get_agent(session: Session, name: str) -> Agent:
    return session.exec(select(Agent).where(Agent.name == name)).one()


def _set_last_heartbeat(db_engine, name: str, dt: datetime | None) -> int:
    with Session(db_engine) as session:
        agent = _get_agent(session, name)
        agent.last_heartbeat = dt
        session.add(agent)
        session.commit()
        return agent.id


def test_checker_marks_stale_active_agent_fault(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stale active agents become fault ('heartbeat lost') with 1 alert and unchanged error_count."""
    notifier_calls: list[str] = []
    events: list[dict] = []

    monkeypatch.setattr(notifier, "send_telegram_alert", lambda msg: notifier_calls.append(msg))

    async def fake_broadcast(event: dict) -> None:
        events.append(event)

    monkeypatch.setattr(ws, "broadcast", fake_broadcast)

    assert (
        client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 12.0, "memory": 30.0},
        ).status_code
        == 200
    )
    events.clear()

    stale_time = utc_now() - timedelta(seconds=20)
    _set_last_heartbeat(db_engine, "Support Bot", stale_time)

    # Also verify fallback when last_heartbeat is NULL on an active agent:
    # use started_at of its open history row as last sign of life.
    with Session(db_engine) as session:
        da = _get_agent(session, "Data Analyzer")
        da.status = "active"
        da.last_heartbeat = None
        da_hist = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == da.id,
                StatusHistory.ended_at.is_(None),
            )
        ).one()
        da_hist.status = "active"
        da_hist.started_at = stale_time
        session.add(da)
        session.add(da_hist)
        session.commit()

    changed = asyncio.run(status.check_once())
    assert changed == ["Support Bot", "Data Analyzer"]

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "fault"
        assert bot.error_count == 0

        bot_history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == bot.id)
            .order_by(StatusHistory.id)
        ).all()
        assert [h.status for h in bot_history] == ["inactive", "active", "fault"]
        assert bot_history[0].ended_at is not None
        assert bot_history[1].ended_at is not None
        assert bot_history[2].ended_at is None

        da = _get_agent(session, "Data Analyzer")
        assert da.status == "fault"
        assert da.error_count == 0

        alerts = session.exec(select(Alert).order_by(Alert.id)).all()
        assert [a.message for a in alerts] == [
            "Support Bot FAULT: heartbeat lost",
            "Data Analyzer FAULT: heartbeat lost",
        ]

    assert notifier_calls == [
        "Support Bot FAULT: heartbeat lost",
        "Data Analyzer FAULT: heartbeat lost",
    ]
    assert [e["type"] for e in events] == ["status", "alert", "status", "alert"]


def test_checker_leaves_fresh_active_agent_untouched(
    client: TestClient, db_engine
) -> None:
    """An active agent with a recent heartbeat is untouched by check_once."""
    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    _set_last_heartbeat(db_engine, "Support Bot", utc_now() - timedelta(seconds=3))

    changed = asyncio.run(status.check_once())
    assert changed == []

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "active"
        assert len(session.exec(select(Alert)).all()) == 0


def test_checker_timeout_boundary_exact_vs_over(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boundary check: age <= HEARTBEAT_TIMEOUT is untouched, age > HEARTBEAT_TIMEOUT faults."""
    monkeypatch.setattr(config, "HEARTBEAT_TIMEOUT", 15)

    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    t0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
    _set_last_heartbeat(db_engine, "Support Bot", t0)

    assert asyncio.run(status.check_once(now=t0 + timedelta(seconds=14.9))) == []
    assert asyncio.run(status.check_once(now=t0 + timedelta(seconds=15.0))) == []

    changed = asyncio.run(status.check_once(now=t0 + timedelta(seconds=15.01)))
    assert changed == ["Support Bot"]

    with Session(db_engine) as session:
        assert _get_agent(session, "Support Bot").status == "fault"


def test_checker_repeated_ticks_create_no_duplicates(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running check_once multiple times after fault creates no duplicate alerts or rows."""
    notifier_calls: list[str] = []
    monkeypatch.setattr(notifier, "send_telegram_alert", lambda msg: notifier_calls.append(msg))

    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    _set_last_heartbeat(db_engine, "Support Bot", utc_now() - timedelta(seconds=25))

    assert asyncio.run(status.check_once()) == ["Support Bot"]
    assert asyncio.run(status.check_once()) == []
    assert asyncio.run(status.check_once()) == []

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert len(session.exec(select(Alert)).all()) == 1
        assert (
            len(session.exec(select(StatusHistory).where(StatusHistory.agent_id == bot.id)).all())
            == 3
        )
    assert len(notifier_calls) == 1


def test_checker_ignores_inactive_and_existing_fault_agents(
    client: TestClient, db_engine
) -> None:
    """Checker never modifies inactive agents or agents already in fault."""
    client.post(
        "/heartbeat",
        json={
            "name": "Data Analyzer",
            "status": "error",
            "cpu": 50.0,
            "memory": 50.0,
            "error": "429 rate limit",
        },
    )
    _set_last_heartbeat(db_engine, "Data Analyzer", utc_now() - timedelta(seconds=60))

    assert asyncio.run(status.check_once()) == []

    with Session(db_engine) as session:
        assert _get_agent(session, "Support Bot").status == "inactive"
        da = _get_agent(session, "Data Analyzer")
        assert da.status == "fault"
        assert da.error_count == 1
        alerts = session.exec(select(Alert)).all()
        assert len(alerts) == 1
        assert alerts[0].message == "Data Analyzer FAULT: 429 rate limit"


def test_recovery_after_heartbeat_lost_fault(client: TestClient, db_engine) -> None:
    """An ok heartbeat recovers an agent from heartbeat-lost fault without creating an alert."""
    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    _set_last_heartbeat(db_engine, "Support Bot", utc_now() - timedelta(seconds=25))
    assert asyncio.run(status.check_once()) == ["Support Bot"]

    rec = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 15.0, "memory": 25.0},
    )
    assert rec.status_code == 200
    assert rec.json() == {"status": "active"}

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "active"
        assert bot.error_count == 0
        assert len(session.exec(select(Alert)).all()) == 1


def test_mark_if_stale_race_case_fresh_agent_returns_false(
    client: TestClient, db_engine
) -> None:
    """mark_if_stale returns False and changes nothing if a fresh heartbeat arrived."""
    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        bot_id = bot.id
        fresh_now = bot.last_heartbeat + timedelta(seconds=5)

    assert asyncio.run(status.mark_if_stale(bot_id, now=fresh_now)) is False

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "active"
        assert len(session.exec(select(Alert)).all()) == 0
        assert (
            len(session.exec(select(StatusHistory).where(StatusHistory.agent_id == bot_id)).all())
            == 2
        )


def test_check_once_continues_when_one_agent_fails(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """An exception handling one agent does not stop check_once from faulting other stale agents."""
    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    client.post(
        "/heartbeat",
        json={"name": "Data Analyzer", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )

    stale_time = utc_now() - timedelta(seconds=25)
    _set_last_heartbeat(db_engine, "Support Bot", stale_time)
    _set_last_heartbeat(db_engine, "Data Analyzer", stale_time)

    real_set_status = status.set_status

    async def flaky_set_status(session, agent, new_status, reason=None, count_error=False, **kwargs):
        if agent.name == "Support Bot":
            raise RuntimeError("Simulated per-agent failure")
        return await real_set_status(
            session, agent, new_status, reason=reason, count_error=count_error, **kwargs
        )

    monkeypatch.setattr(status, "set_status", flaky_set_status)

    with caplog.at_level(logging.WARNING, logger="agentra.status"):
        changed = asyncio.run(status.check_once())

    assert changed == ["Data Analyzer"]
    assert any("Support Bot" in rec.message for rec in caplog.records)

    with Session(db_engine) as session:
        assert _get_agent(session, "Support Bot").status == "active"
        assert _get_agent(session, "Data Analyzer").status == "fault"


def test_checker_loop_survives_exception_and_keeps_running(
    db_engine, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """checker_loop logs a warning on tick error and continues ticking until cancelled."""
    monkeypatch.setattr(config, "CHECK_INTERVAL", 0.01)

    calls = 0

    async def run_loop_test() -> None:
        nonlocal calls
        second_tick = asyncio.Event()

        async def flaky_check_once(now=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Simulated tick exception")
            second_tick.set()
            return []

        monkeypatch.setattr(status, "check_once", flaky_check_once)

        task = status.start_checker()
        await asyncio.wait_for(second_tick.wait(), timeout=1.0)
        await status.stop_checker()
        assert task.done()

    with caplog.at_level(logging.WARNING, logger="agentra.status"):
        asyncio.run(run_loop_test())

    assert calls >= 2
    assert any("Simulated tick exception" in rec.message for rec in caplog.records)


def test_startup_reset_resets_active_and_fault_to_inactive_only(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup reset moves active/fault agents to inactive with no alert or error_count change."""
    notifier_calls: list[str] = []
    monkeypatch.setattr(notifier, "send_telegram_alert", lambda msg: notifier_calls.append(msg))

    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    client.post(
        "/heartbeat",
        json={
            "name": "Data Analyzer",
            "status": "error",
            "cpu": 60.0,
            "memory": 70.0,
            "error": "401 Unauthorized",
        },
    )
    notifier_calls.clear()

    reset_count = asyncio.run(status.reset_agents_on_startup())
    assert reset_count == 2
    assert notifier_calls == []

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        da = _get_agent(session, "Data Analyzer")
        helper = _get_agent(session, "Code Helper")

        assert bot.status == "inactive"
        assert da.status == "inactive"
        assert helper.status == "inactive"
        assert da.error_count == 1

        # Support Bot: inactive -> active -> inactive (3 rows, 1 open).
        bot_hist = session.exec(
            select(StatusHistory).where(StatusHistory.agent_id == bot.id).order_by(StatusHistory.id)
        ).all()
        assert [h.status for h in bot_hist] == ["inactive", "active", "inactive"]
        assert bot_hist[-1].ended_at is None

        # Data Analyzer: inactive -> fault -> inactive (3 rows, 1 open).
        da_hist = session.exec(
            select(StatusHistory).where(StatusHistory.agent_id == da.id).order_by(StatusHistory.id)
        ).all()
        assert [h.status for h in da_hist] == ["inactive", "fault", "inactive"]
        assert da_hist[-1].ended_at is None

        # Code Helper was already inactive -> still exactly 1 history row.
        helper_hist = session.exec(
            select(StatusHistory).where(StatusHistory.agent_id == helper.id)
        ).all()
        assert len(helper_hist) == 1
        assert helper_hist[0].ended_at is None

        # Only the original fault alert exists; startup reset created no alert.
        assert len(session.exec(select(Alert)).all()) == 1


def test_lifespan_with_checker_enabled_starts_and_stops_cleanly(
    db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """App lifespan starts checker when CHECKER_ENABLED=True and cancels it cleanly on exit."""
    monkeypatch.setattr(config, "CHECKER_ENABLED", True)
    monkeypatch.setattr(config, "CHECK_INTERVAL", 0.02)
    # Accelerated test clock below production startup range check.
    monkeypatch.setattr(config, "validate_settings", lambda: None)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with TestClient(app) as live_client:
            assert status._checker_task is not None
            assert not status._checker_task.done()
            assert live_client.get("/health").status_code == 200
            time.sleep(0.05)

        assert status._checker_task is None

    pending_warnings = [
        str(w.message)
        for w in caught
        if "Task was destroyed but it is pending" in str(w.message)
    ]
    assert pending_warnings == []
