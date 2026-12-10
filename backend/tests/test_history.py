"""Integration tests for GET /agents/{id}/history."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from app.models import Agent, StatusHistory
from app.routers import history as history_router
from scripts.check_invariants import run_invariants_check


def test_history_unknown_and_invalid_agent_id(client: TestClient) -> None:
    """Unknown agent ID returns 404 and non-integer ID returns 422."""
    res_404 = client.get("/agents/9999/history")
    assert res_404.status_code == 404
    assert "detail" in res_404.json()

    res_422 = client.get("/agents/not-an-int/history")
    assert res_422.status_code == 422


def test_history_empty_rows_returns_zeros_and_all_status_keys(
    client: TestClient, db_engine
) -> None:
    """An agent with zero history rows returns empty rows, 0.0 totals, and 0.0 uptime."""
    with Session(db_engine) as session:
        session.execute(
            text("DELETE FROM statushistory WHERE agent_id = :aid"),
            {"aid": 1},
        )
        session.commit()

    res = client.get("/agents/1/history")
    assert res.status_code == 200
    assert res.json() == {
        "rows": [],
        "seconds_by_status": {
            "active": 0.0,
            "fault": 0.0,
            "inactive": 0.0,
        },
        "uptime_percent": 0.0,
    }


def test_history_single_open_row_and_missing_statuses_still_present(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single seeded inactive row reports all 3 status keys, Z timestamp, and 0.0 uptime."""
    t0 = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
    with Session(db_engine) as session:
        row = session.exec(
            select(StatusHistory).where(StatusHistory.agent_id == 1)
        ).one()
        row.started_at = t0
        row.ended_at = None
        session.add(row)
        session.commit()

    monkeypatch.setattr(history_router, "utc_now", lambda: t0 + timedelta(seconds=25))

    res = client.get("/agents/1/history")
    assert res.status_code == 200
    body = res.json()

    assert len(body["rows"]) == 1
    assert body["rows"][0]["status"] == "inactive"
    assert body["rows"][0]["started_at"] == "2026-12-10T10:00:00Z"
    assert body["rows"][0]["ended_at"] is None
    assert body["seconds_by_status"] == {
        "active": 0.0,
        "fault": 0.0,
        "inactive": 25.0,
    }
    assert body["uptime_percent"] == 0.0

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_history_multiple_closed_plus_open_row_order_totals_and_uptime(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify newest-first order, exact durations, Z timestamps, uptime, and invariants."""
    t0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=45)    # inactive: 45s
    t2 = t1 + timedelta(seconds=90)    # active: 90s
    t3 = t2 + timedelta(seconds=15)    # fault: 15s
    now = t3 + timedelta(seconds=30.5)  # active (open): 30.5s -> total active = 120.5s

    # Trigger real transitions via heartbeats so alerts/error_count stay consistent.
    assert (
        client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "error",
                "cpu": 50.0,
                "memory": 60.0,
                "error": "simulated failure",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 12.0, "memory": 25.0},
        ).status_code
        == 200
    )

    with Session(db_engine) as session:
        bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        rows = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == bot.id)
            .order_by(StatusHistory.id)
        ).all()
        assert [r.status for r in rows] == ["inactive", "active", "fault", "active"]

        rows[0].started_at = t0
        rows[0].ended_at = t1
        rows[1].started_at = t1
        rows[1].ended_at = t2
        rows[2].started_at = t2
        rows[2].ended_at = t3
        rows[3].started_at = t3
        rows[3].ended_at = None
        for r in rows:
            session.add(r)
        session.commit()
        expected_ids_newest_first = [r.id for r in reversed(rows)]
        bot_id = bot.id

    monkeypatch.setattr(history_router, "utc_now", lambda: now)

    res = client.get(f"/agents/{bot_id}/history")
    assert res.status_code == 200
    body = res.json()

    assert [r["id"] for r in body["rows"]] == expected_ids_newest_first
    assert [r["status"] for r in body["rows"]] == [
        "active",
        "fault",
        "active",
        "inactive",
    ]
    assert body["rows"][0]["started_at"] == "2026-12-10T12:02:30Z"
    assert body["rows"][0]["ended_at"] is None
    assert body["rows"][1]["started_at"] == "2026-12-10T12:02:15Z"
    assert body["rows"][1]["ended_at"] == "2026-12-10T12:02:30Z"
    assert body["rows"][2]["started_at"] == "2026-12-10T12:00:45Z"
    assert body["rows"][2]["ended_at"] == "2026-12-10T12:02:15Z"
    assert body["rows"][3]["started_at"] == "2026-12-10T12:00:00Z"
    assert body["rows"][3]["ended_at"] == "2026-12-10T12:00:45Z"

    for row in body["rows"]:
        assert row["started_at"].endswith("Z")
        if row["ended_at"] is not None:
            assert row["ended_at"].endswith("Z")

    assert body["seconds_by_status"] == {
        "active": 120.5,
        "fault": 15.0,
        "inactive": 45.0,
    }
    # 120.5 / (120.5 + 15.0 + 45.0) * 100 = 66.7590... -> 66.76
    assert body["uptime_percent"] == 66.76

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_history_open_row_duration_grows_with_time_and_is_read_only(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open row seconds grow as controlled 'now' advances without mutating DB rows."""
    t0 = datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC)
    assert (
        client.post(
            "/heartbeat",
            json={"name": "Data Analyzer", "status": "ok", "cpu": 10.0, "memory": 20.0},
        ).status_code
        == 200
    )

    with Session(db_engine) as session:
        da = session.exec(select(Agent).where(Agent.name == "Data Analyzer")).one()
        rows = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == da.id)
            .order_by(StatusHistory.id)
        ).all()
        assert [r.status for r in rows] == ["inactive", "active"]
        rows[0].started_at = t0
        rows[0].ended_at = t0 + timedelta(seconds=20)
        rows[1].started_at = t0 + timedelta(seconds=20)
        rows[1].ended_at = None
        session.add(rows[0])
        session.add(rows[1])
        session.commit()
        da_id = da.id

    fake_now = [t0 + timedelta(seconds=40)]  # inactive=20, active=20 -> 50.0%
    monkeypatch.setattr(history_router, "utc_now", lambda: fake_now[0])

    first = client.get(f"/agents/{da_id}/history").json()
    assert first["seconds_by_status"] == {
        "active": 20.0,
        "fault": 0.0,
        "inactive": 20.0,
    }
    assert first["uptime_percent"] == 50.0

    # Advance "now" by 60 seconds: inactive=20, active=80 -> 80.0%
    fake_now[0] = t0 + timedelta(seconds=100)
    second = client.get(f"/agents/{da_id}/history").json()
    assert second["seconds_by_status"] == {
        "active": 80.0,
        "fault": 0.0,
        "inactive": 20.0,
    }
    assert second["uptime_percent"] == 80.0
    assert second["rows"] == first["rows"]

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]
