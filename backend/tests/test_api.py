"""API and database seeding tests running against the PostgreSQL test database."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.main import app
from app.models import Agent, StatusHistory, serialize_utc
from app.seed import seed_initial_agents


def test_scaffold_health_agents_and_stub(client: TestClient, db_engine) -> None:
    """Verify /health, seeded GET /agents, initial history rows, and 501 stub routes."""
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
