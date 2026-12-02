"""Smoke tests for the initial Agentra backend scaffold."""

from datetime import datetime, timezone
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select

from app import database
from app.main import app
from app.models import StatusHistory, serialize_utc


def test_scaffold_health_agents_and_stub(tmp_path, monkeypatch) -> None:
    """Verify /health, seeded GET /agents, initial history rows, and 501 stub routes."""
    temp_db = tmp_path / "test_agentra.db"
    test_engine = create_engine(
        f"sqlite:///{temp_db.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(database, "engine", test_engine)

    assert (
        serialize_utc(datetime(2026, 12, 2, 10, 15, 30, tzinfo=timezone.utc))
        == "2026-12-02T10:15:30Z"
    )

    with TestClient(app) as client:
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

        with Session(test_engine) as session:
            history_rows = session.exec(select(StatusHistory)).all()
            assert len(history_rows) == 3
            assert all(row.status == "inactive" for row in history_rows)
            assert all(row.ended_at is None for row in history_rows)

        heartbeat_res = client.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "ok",
                "cpu": 10.0,
                "memory": 25.0,
            },
        )
        assert heartbeat_res.status_code == 501
        assert "Not implemented yet" in heartbeat_res.json()["detail"]

        history_res = client.get("/agents/1/history")
        assert history_res.status_code == 501
