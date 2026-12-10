"""API, status engine, concurrency, and database tests against PostgreSQL agentra_test."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import config, notifier, status, ws
from app.main import app
from app.models import Agent, Alert, StatusHistory, serialize_utc
from app.seed import seed_initial_agents


def _get_agent(session: Session, name: str) -> Agent:
    return session.exec(select(Agent).where(Agent.name == name)).one()


def test_scaffold_health_agents_and_history(client: TestClient, db_engine) -> None:
    """Verify /health, seeded GET /agents, initial history rows, and GET /agents/{id}/history."""
    assert (
        serialize_utc(datetime(2026, 12, 2, 10, 15, 30, tzinfo=timezone.utc))
        == "2026-12-02T10:15:30Z"
    )

    health_res = client.get("/health")
    assert health_res.status_code == 200
    assert health_res.json() == {"status": "ok", "service": "agentra"}

    agents_res = client.get("/agents")
    assert agents_res.status_code == 200
    agent_list = agents_res.json()
    assert len(agent_list) == 3
    assert [a["name"] for a in agent_list] == [
        "Support Bot",
        "Data Analyzer",
        "Code Helper",
    ]
    assert all(a["status"] == "inactive" for a in agent_list)
    assert all(a["last_heartbeat"] is None for a in agent_list)

    with Session(db_engine) as session:
        history_rows = session.exec(select(StatusHistory)).all()
        assert len(history_rows) == 3
        assert all(row.status == "inactive" for row in history_rows)
        assert all(row.ended_at is None for row in history_rows)

    history_res = client.get("/agents/1/history")
    assert history_res.status_code == 200
    history_body = history_res.json()
    assert set(history_body.keys()) == {"rows", "seconds_by_status", "uptime_percent"}
    assert len(history_body["rows"]) == 1
    assert history_body["rows"][0]["status"] == "inactive"
    assert history_body["rows"][0]["ended_at"] is None


def test_seeding_twice_leaves_three_agents_and_unique_name(db_engine) -> None:
    """Verify starting twice or calling seed twice does not duplicate agents or history."""
    with TestClient(app) as client_one:
        assert client_one.get("/agents").status_code == 200

    with TestClient(app) as client_two:
        res = client_two.get("/agents")
        assert res.status_code == 200
        assert len(res.json()) == 3

    assert seed_initial_agents(db_engine) == 0

    with Session(db_engine) as session:
        agents = session.exec(select(Agent)).all()
        history_rows = session.exec(select(StatusHistory)).all()
        assert len(agents) == 3
        assert len(history_rows) == 3

        duplicate = Agent(name="Support Bot", description="Duplicate test")
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_heartbeat_unknown_name_returns_404(client: TestClient, db_engine) -> None:
    """Unknown agent names return 404 and create no agents, history, or alerts."""
    res = client.post(
        "/heartbeat",
        json={"name": "Ghost Agent", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    assert res.status_code == 404

    with Session(db_engine) as session:
        assert len(session.exec(select(Agent)).all()) == 3
        assert len(session.exec(select(StatusHistory)).all()) == 3
        assert len(session.exec(select(Alert)).all()) == 0


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"status": "ok", "cpu": 10.0, "memory": 20.0},
        {"name": "", "status": "ok", "cpu": 10.0, "memory": 20.0},
        {"name": "   ", "status": "ok", "cpu": 10.0, "memory": 20.0},
        {"name": "Support Bot", "status": "banana", "cpu": 10.0, "memory": 20.0},
        {"name": "Support Bot", "status": "ok", "cpu": -5.0, "memory": 20.0},
        {"name": "Support Bot", "status": "ok", "cpu": 150.0, "memory": 20.0},
        {"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": -1.0},
        {"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 101.0},
        {
            "name": "Support Bot",
            "status": "error",
            "cpu": 10.0,
            "memory": 20.0,
            "error": "x" * 501,
        },
    ],
)
def test_heartbeat_invalid_payloads_return_422(client: TestClient, bad_payload) -> None:
    """Invalid heartbeat payloads return HTTP 422."""
    res = client.post("/heartbeat", json=bad_payload)
    assert res.status_code == 422


def test_ok_and_repeated_ok_transitions_and_history(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First 'ok' activates agent and opens new history row; repeat 'ok' updates metrics only."""
    events: list[dict] = []

    async def fake_broadcast(event: dict) -> None:
        events.append(event)

    monkeypatch.setattr(ws, "broadcast", fake_broadcast)

    res1 = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 12.5, "memory": 35.0},
    )
    assert res1.status_code == 200
    assert res1.json() == {"status": "active"}

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "active"
        assert bot.cpu == 12.5
        assert bot.memory == 35.0
        assert bot.last_heartbeat is not None
        assert bot.error_count == 0

        bot_history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == bot.id)
            .order_by(StatusHistory.id)
        ).all()
        assert len(bot_history) == 2
        assert bot_history[0].status == "inactive"
        assert bot_history[0].ended_at is not None
        assert bot_history[1].status == "active"
        assert bot_history[1].ended_at is None

        assert len(session.exec(select(Alert)).all()) == 0

    assert [e["type"] for e in events] == ["status", "metrics"]
    assert set(events[0].keys()) == {
        "type",
        "agent_id",
        "agent",
        "old_status",
        "status",
        "status_since",
    }
    assert events[0]["agent_id"] == 1
    assert events[0]["agent"] == "Support Bot"
    assert events[0]["old_status"] == "inactive"
    assert events[0]["status"] == "active"
    assert events[0]["status_since"].endswith("Z")
    assert events[1]["last_heartbeat"].endswith("Z")

    # Verify GET /agents returns the updated status and Z timestamp.
    agents_res = client.get("/agents")
    assert agents_res.status_code == 200
    bot_json = next(a for a in agents_res.json() if a["name"] == "Support Bot")
    assert bot_json["status"] == "active"
    assert bot_json["last_heartbeat"].endswith("Z")

    # Repeated 'ok' creates no new history row and no alert.
    events.clear()
    res2 = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 22.0, "memory": 40.0},
    )
    assert res2.status_code == 200
    assert res2.json() == {"status": "active"}

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.cpu == 22.0
        assert bot.memory == 40.0
        bot_history = session.exec(
            select(StatusHistory).where(StatusHistory.agent_id == bot.id)
        ).all()
        assert len(bot_history) == 2
        assert len(session.exec(select(Alert)).all()) == 0

    assert [e["type"] for e in events] == ["metrics"]


def test_error_repeats_recovery_and_error_ok_error(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify error transitions, repeat error suppression, recovery, and error->ok->error."""
    events: list[dict] = []

    async def fake_broadcast(event: dict) -> None:
        events.append(event)

    monkeypatch.setattr(ws, "broadcast", fake_broadcast)

    assert (
        client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 25.0},
        ).status_code
        == 200
    )

    # Active -> Fault
    events.clear()
    err1 = client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 55.0,
            "memory": 60.0,
            "error": "Rate limit reached (429)",
        },
    )
    assert err1.status_code == 200
    assert err1.json() == {"status": "fault"}

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "fault"
        assert bot.error_count == 1
        alerts = session.exec(select(Alert).order_by(Alert.id)).all()
        assert len(alerts) == 1
        assert alerts[0].message == "Support Bot FAULT: Rate limit reached (429)"
        history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == bot.id)
            .order_by(StatusHistory.id)
        ).all()
        assert [h.status for h in history] == ["inactive", "active", "fault"]
        assert history[0].ended_at is not None
        assert history[1].ended_at is not None
        assert history[2].ended_at is None

    assert [e["type"] for e in events] == ["status", "alert", "metrics"]

    # Repeated error stays in fault with error_count=1 and 1 alert.
    events.clear()
    err2 = client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 58.0,
            "memory": 62.0,
            "error": "Rate limit reached (429)",
        },
    )
    assert err2.status_code == 200
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.error_count == 1
        assert bot.cpu == 58.0
        assert len(session.exec(select(Alert)).all()) == 1
        assert (
            len(session.exec(select(StatusHistory).where(StatusHistory.agent_id == bot.id)).all())
            == 3
        )
    assert [e["type"] for e in events] == ["metrics"]

    # Recovery: ok after fault -> active, no new alert, error_count unchanged.
    events.clear()
    rec = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 15.0, "memory": 30.0},
    )
    assert rec.status_code == 200
    assert rec.json() == {"status": "active"}
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "active"
        assert bot.error_count == 1
        assert len(session.exec(select(Alert)).all()) == 1
    assert [e["type"] for e in events] == ["status", "metrics"]

    # Second error without explicit message -> error_count=2, two alerts, default reason.
    err3 = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "error", "cpu": 70.0, "memory": 65.0},
    )
    assert err3.status_code == 200
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "fault"
        assert bot.error_count == 2
        alerts = session.exec(select(Alert).order_by(Alert.id)).all()
        assert len(alerts) == 2
        assert alerts[1].message == "Support Bot FAULT: agent reported an error"


def test_stop_ignore_window_clear_and_expiry(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop window ignores heartbeats until clear_stopped or STOP_IGNORE_SECONDS elapses."""
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        bot_id = bot.id

    fake_now = [1000.0]
    monkeypatch.setattr(status.time, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(config, "STOP_IGNORE_SECONDS", 10)

    status.mark_stopped(bot_id)
    ignored = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 44.0, "memory": 55.0},
    )
    assert ignored.status_code == 200
    assert ignored.json() == {"ok": True, "status": "ignored"}

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "inactive"
        assert bot.cpu == 0.0
        assert bot.last_heartbeat is None
        assert len(session.exec(select(StatusHistory).where(StatusHistory.agent_id == bot.id)).all()) == 1
        assert len(session.exec(select(Alert)).all()) == 0

    # After clear_stopped, heartbeat is accepted immediately.
    status.clear_stopped(bot_id)
    accepted_after_clear = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 18.0, "memory": 32.0},
    )
    assert accepted_after_clear.status_code == 200
    assert accepted_after_clear.json() == {"status": "active"}

    # Mark stopped again, advance clock past STOP_IGNORE_SECONDS, verify accepted.
    status.mark_stopped(bot_id)
    still_ignored = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "error", "cpu": 99.0, "memory": 99.0},
    )
    assert still_ignored.json() == {"ok": True, "status": "ignored"}

    fake_now[0] += 10.1
    accepted_after_expiry = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "error", "cpu": 40.0, "memory": 50.0, "error": "timeout"},
    )
    assert accepted_after_expiry.status_code == 200
    assert accepted_after_expiry.json() == {"status": "fault"}


def test_db_rejects_second_open_history_row(client: TestClient, db_engine) -> None:
    """PostgreSQL partial unique index rejects a second ended_at=NULL row per agent."""
    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        second_open = StatusHistory(
            agent_id=bot.id,
            status="active",
            ended_at=None,
        )
        session.add(second_open)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_notifier_called_once_and_exception_does_not_break_heartbeat(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Notifier fires once per fault transition and exceptions do not fail HTTP 200."""
    calls: list[str] = []

    def record_alert(text: str) -> None:
        calls.append(text)

    monkeypatch.setattr(notifier, "send_telegram_alert", record_alert)

    client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
    )
    assert calls == []

    client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 60.0,
            "memory": 70.0,
            "error": "401 Unauthorized",
        },
    )
    assert calls == ["Support Bot FAULT: 401 Unauthorized"]

    # Repeated error must not trigger notifier again.
    client.post(
        "/heartbeat",
        json={
            "name": "Support Bot",
            "status": "error",
            "cpu": 65.0,
            "memory": 72.0,
            "error": "401 Unauthorized",
        },
    )
    assert len(calls) == 1

    # Now test a failing notifier on Data Analyzer.
    def exploding_alert(text: str) -> None:
        raise RuntimeError("Telegram network failure")

    monkeypatch.setattr(notifier, "send_telegram_alert", exploding_alert)
    res = client.post(
        "/heartbeat",
        json={
            "name": "Data Analyzer",
            "status": "error",
            "cpu": 50.0,
            "memory": 50.0,
            "error": "API timeout",
        },
    )
    assert res.status_code == 200
    assert res.json() == {"status": "fault"}
    with Session(db_engine) as session:
        da = _get_agent(session, "Data Analyzer")
        assert da.status == "fault"
        assert da.error_count == 1


def test_set_status_stop_and_heartbeat_lost_do_not_increment_error_count(
    client: TestClient, db_engine
) -> None:
    """Stop (inactive) and heartbeat-lost (count_error=False) leave error_count unchanged."""
    client.post(
        "/heartbeat",
        json={"name": "Code Helper", "status": "ok", "cpu": 15.0, "memory": 30.0},
    )

    with Session(db_engine) as session:
        agent = _get_agent(session, "Code Helper")
        changed_stop = asyncio.run(
            status.set_status(
                session,
                agent,
                "inactive",
                reason="stopped by user",
                count_error=False,
            )
        )
        assert changed_stop is True
        assert agent.status == "inactive"
        assert agent.error_count == 0
        assert len(session.exec(select(Alert)).all()) == 0

        changed_lost = asyncio.run(
            status.set_status(
                session,
                agent,
                "fault",
                reason="heartbeat lost",
                count_error=False,
            )
        )
        assert changed_lost is True
        assert agent.status == "fault"
        assert agent.error_count == 0
        alerts = session.exec(select(Alert)).all()
        assert len(alerts) == 1
        assert alerts[0].message == "Code Helper FAULT: heartbeat lost"


def test_simultaneous_error_heartbeats_produce_single_fault_and_alert(
    client: TestClient, db_engine
) -> None:
    """Two concurrent error heartbeats serialize on FOR UPDATE and emit one fault/alert."""
    assert (
        client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
        ).status_code
        == 200
    )

    barrier = threading.Barrier(2)

    def send_concurrent_error(idx: int) -> int:
        local_client = TestClient(app)
        barrier.wait(timeout=5)
        res = local_client.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "error",
                "cpu": 60.0 + idx,
                "memory": 50.0,
                "error": "Concurrent 429",
            },
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send_concurrent_error, i) for i in range(2)]
        statuses = [f.result(timeout=10) for f in futures]

    assert statuses == [200, 200]

    with Session(db_engine) as session:
        bot = _get_agent(session, "Support Bot")
        assert bot.status == "fault"
        assert bot.error_count == 1
        alerts = session.exec(select(Alert).where(Alert.agent_id == bot.id)).all()
        assert len(alerts) == 1
        assert alerts[0].message == "Support Bot FAULT: Concurrent 429"
        open_rows = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == bot.id,
                StatusHistory.ended_at.is_(None),
            )
        ).all()
        assert len(open_rows) == 1
        assert open_rows[0].status == "fault"
