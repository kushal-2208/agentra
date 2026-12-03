"""Tests for Phase 4 alerts endpoints, ack/ack-all, final GET /agents shape, and OpenAPI."""

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import Agent, StatusHistory, serialize_utc


def _send_hb(client: TestClient, name: str, status_val: str, error: str | None = None):
    payload = {
        "name": name,
        "status": status_val,
        "cpu": 25.0,
        "memory": 45.0,
    }
    if error is not None:
        payload["error"] = error
    res = client.post("/heartbeat", json=payload)
    assert res.status_code == 200
    return res


def test_alerts_empty_list(client: TestClient) -> None:
    """GET /alerts returns [] when no alerts exist."""
    res = client.get("/alerts")
    assert res.status_code == 200
    assert res.json() == []


def test_alerts_list_fields_ordering_filters_and_validation(client: TestClient) -> None:
    """Verify alert creation via /heartbeat, newest-first order, filters, and 422 bounds."""
    _send_hb(client, "Support Bot", "error", "First error")
    _send_hb(client, "Support Bot", "ok")
    _send_hb(client, "Support Bot", "error", "Second error")
    _send_hb(client, "Data Analyzer", "error", "Analyzer error")

    all_res = client.get("/alerts")
    assert all_res.status_code == 200
    items = all_res.json()
    assert len(items) == 3

    expected_keys = {"id", "agent_id", "agent", "message", "created_at", "acknowledged"}
    for item in items:
        assert set(item.keys()) == expected_keys
        assert item["created_at"].endswith("Z")
        assert item["acknowledged"] is False

    # Ordered newest first (created_at desc, id desc).
    assert [item["message"] for item in items] == [
        "Data Analyzer FAULT: Analyzer error",
        "Support Bot FAULT: Second error",
        "Support Bot FAULT: First error",
    ]
    assert [item["agent"] for item in items] == [
        "Data Analyzer",
        "Support Bot",
        "Support Bot",
    ]

    # limit query param
    limit_res = client.get("/alerts?limit=1")
    assert limit_res.status_code == 200
    assert len(limit_res.json()) == 1
    assert limit_res.json()[0]["message"] == "Data Analyzer FAULT: Analyzer error"

    assert client.get("/alerts?limit=0").status_code == 422
    assert client.get("/alerts?limit=201").status_code == 422
    assert client.get("/alerts?acknowledged=notabool").status_code == 422

    # agent_id filter
    agents = client.get("/agents").json()
    support_id = next(a["id"] for a in agents if a["name"] == "Support Bot")
    support_alerts = client.get(f"/alerts?agent_id={support_id}").json()
    assert len(support_alerts) == 2
    assert all(a["agent"] == "Support Bot" for a in support_alerts)

    assert client.get("/alerts?agent_id=9999").json() == []


def test_ack_single_alert_idempotent_validation_and_no_side_effects(
    client: TestClient, db_engine
) -> None:
    """Verify POST /alerts/{id}/ack, idempotency, 404/422, and unchanged agent/history."""
    _send_hb(client, "Support Bot", "error", "Rate limit 429")
    _send_hb(client, "Data Analyzer", "error", "Timeout")

    with Session(db_engine) as session:
        before_history = session.exec(select(StatusHistory).order_by(StatusHistory.id)).all()
        before_bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        before_snapshot = (
            before_bot.status,
            before_bot.error_count,
            [(h.id, h.status, h.ended_at) for h in before_history],
        )

    alerts = client.get("/alerts").json()
    support_alert = next(a for a in alerts if a["agent"] == "Support Bot")
    alert_id = support_alert["id"]

    ack1 = client.post(f"/alerts/{alert_id}/ack")
    assert ack1.status_code == 200
    body1 = ack1.json()
    assert body1["ok"] is True
    assert body1["alert"]["id"] == alert_id
    assert body1["alert"]["agent"] == "Support Bot"
    assert body1["alert"]["acknowledged"] is True
    assert body1["alert"]["created_at"].endswith("Z")

    # Idempotent second ack returns same 200 payload.
    ack2 = client.post(f"/alerts/{alert_id}/ack")
    assert ack2.status_code == 200
    assert ack2.json() == body1

    # Filters reflect acknowledged state cleanly.
    unack = client.get("/alerts?acknowledged=false").json()
    acked = client.get("/alerts?acknowledged=true").json()
    assert [a["agent"] for a in unack] == ["Data Analyzer"]
    assert [a["id"] for a in acked] == [alert_id]

    # Error cases: 404 unknown id, 422 non-int id.
    assert client.post("/alerts/9999/ack").status_code == 404
    assert client.post("/alerts/abc/ack").status_code == 422

    # Agent status, error_count, and history rows untouched.
    with Session(db_engine) as session:
        after_history = session.exec(select(StatusHistory).order_by(StatusHistory.id)).all()
        after_bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        after_snapshot = (
            after_bot.status,
            after_bot.error_count,
            [(h.id, h.status, h.ended_at) for h in after_history],
        )
        assert after_snapshot == before_snapshot


def test_ack_all_alerts(client: TestClient) -> None:
    """POST /alerts/ack-all acknowledges remaining alerts once and returns 0 thereafter."""
    empty_ack = client.post("/alerts/ack-all")
    assert empty_ack.status_code == 200
    assert empty_ack.json() == {"ok": True, "acknowledged": 0}

    _send_hb(client, "Support Bot", "error", "Error 1")
    _send_hb(client, "Support Bot", "ok")
    _send_hb(client, "Support Bot", "error", "Error 2")
    _send_hb(client, "Data Analyzer", "error", "Error 3")

    first_id = min(a["id"] for a in client.get("/alerts").json())
    assert client.post(f"/alerts/{first_id}/ack").status_code == 200

    res1 = client.post("/alerts/ack-all")
    assert res1.status_code == 200
    assert res1.json() == {"ok": True, "acknowledged": 2}

    res2 = client.post("/alerts/ack-all")
    assert res2.status_code == 200
    assert res2.json() == {"ok": True, "acknowledged": 0}

    assert client.get("/alerts?acknowledged=false").json() == []
    assert len(client.get("/alerts?acknowledged=true").json()) == 3


def test_agents_final_shape_with_status_since(client: TestClient, db_engine) -> None:
    """GET /agents returns expected fields ordered by id with accurate status_since."""
    res_initial = client.get("/agents")
    assert res_initial.status_code == 200
    agents = res_initial.json()
    assert [a["id"] for a in agents] == [1, 2, 3]

    expected_keys = {
        "id",
        "name",
        "description",
        "status",
        "cpu",
        "memory",
        "error_count",
        "last_heartbeat",
        "status_since",
    }
    with Session(db_engine) as session:
        open_by_agent = {
            row.agent_id: serialize_utc(row.started_at)
            for row in session.exec(
                select(StatusHistory).where(StatusHistory.ended_at.is_(None))
            ).all()
        }

    for agent_json in agents:
        assert set(agent_json.keys()) == expected_keys
        assert agent_json["last_heartbeat"] is None
        assert agent_json["status_since"].endswith("Z")
        assert agent_json["status_since"] == open_by_agent[agent_json["id"]]

    # Send an ok heartbeat to Support Bot and verify active + last_heartbeat + updated status_since.
    _send_hb(client, "Support Bot", "ok")
    res_after = client.get("/agents")
    assert res_after.status_code == 200
    bot_json = next(a for a in res_after.json() if a["name"] == "Support Bot")

    with Session(db_engine) as session:
        bot_open = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == bot_json["id"],
                StatusHistory.ended_at.is_(None),
            )
        ).one()
        expected_since = serialize_utc(bot_open.started_at)

    assert bot_json["status"] == "active"
    assert bot_json["last_heartbeat"] is not None
    assert bot_json["last_heartbeat"].endswith("Z")
    assert bot_json["status_since"] == expected_since
    assert bot_json["status_since"].endswith("Z")


def test_openapi_contains_agent_and_alert_schemas(client: TestClient) -> None:
    """OpenAPI schema exposes typed Agent and Alert response models."""
    res = client.get("/openapi.json")
    assert res.status_code == 200
    spec = res.json()
    schemas = spec["components"]["schemas"]
    assert "AgentRead" in schemas
    assert "status_since" in schemas["AgentRead"]["properties"]
    assert "AlertRead" in schemas
    assert "AlertAckResponse" in schemas
    assert "AlertAckAllResponse" in schemas
    assert "/alerts" in spec["paths"]
    assert "/alerts/ack-all" in spec["paths"]
    assert "/alerts/{id}/ack" in spec["paths"]
