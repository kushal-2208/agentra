"""Integration tests for /agents/{id}/start, /stop, and /restart control routes."""

from pathlib import Path

import psutil
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, process_manager, status, ws
from app.main import app
from app.models import Agent, Alert, StatusHistory
from scripts.check_invariants import run_invariants_check


@pytest.fixture(autouse=True)
def dummy_agent_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use a sleeping dummy script in place of agents/agent.py and clean up children."""
    script = tmp_path / "dummy_agent.py"
    script.write_text(
        "import time\ntime.sleep(60)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "AGENT_SCRIPT_PATH", script)
    monkeypatch.setattr(process_manager, "LOG_DIR", tmp_path / "logs")
    try:
        yield
    finally:
        process_manager.stop_all()


def test_control_unknown_agent_returns_404(client: TestClient) -> None:
    """POST /agents/{id}/start, /stop, /restart return 404 for unknown agent IDs."""
    for action in ("start", "stop", "restart"):
        res = client.post(f"/agents/9999/{action}")
        assert res.status_code == 404
        assert "detail" in res.json()


def test_start_twice_spawns_one_process_and_returns_db_status(
    client: TestClient, db_engine
) -> None:
    """start returns current DB status and calling start twice spawns only one process."""
    res1 = client.post("/agents/1/start")
    assert res1.status_code == 200
    assert res1.json() == {"id": 1, "name": "Support Bot", "status": "inactive"}
    assert process_manager.is_running("Support Bot") is True
    first_pid = process_manager._processes["Support Bot"].pid

    res2 = client.post("/agents/1/start")
    assert res2.status_code == 200
    assert res2.json() == {"id": 1, "name": "Support Bot", "status": "inactive"}
    assert process_manager._processes["Support Bot"].pid == first_pid

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_stop_active_agent_sets_inactive_no_alert_and_ignores_late_heartbeat(
    client: TestClient, db_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stop terminates child, marks inactive with no alert, and ignores late heartbeats."""
    events: list[dict] = []

    async def fake_broadcast(event: dict) -> None:
        events.append(event)

    monkeypatch.setattr(ws, "broadcast", fake_broadcast)

    start_res = client.post("/agents/1/start")
    assert start_res.status_code == 200
    child_pid = process_manager._processes["Support Bot"].pid

    # Simulate the agent becoming active via its first ok heartbeat.
    hb_ok = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 15.0, "memory": 32.0},
    )
    assert hb_ok.status_code == 200
    assert hb_ok.json() == {"status": "active"}
    events.clear()

    stop_res = client.post("/agents/1/stop")
    assert stop_res.status_code == 200
    assert stop_res.json() == {"id": 1, "name": "Support Bot", "status": "inactive"}
    assert process_manager.is_running("Support Bot") is False
    assert not psutil.pid_exists(child_pid)
    assert status.is_stop_ignored(1) is True

    # Stop emits a single 'status' event and zero 'alert' events.
    assert [e["type"] for e in events] == ["status"]
    assert events[0]["old_status"] == "active"
    assert events[0]["status"] == "inactive"

    # Late in-flight heartbeat during the stop-ignore window is ignored cleanly.
    late_hb = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 18.0, "memory": 34.0},
    )
    assert late_hb.status_code == 200
    assert late_hb.json() == {"ok": True, "status": "ignored"}

    with Session(db_engine) as session:
        bot = session.get(Agent, 1)
        assert bot is not None
        assert bot.status == "inactive"
        assert bot.error_count == 0
        assert session.exec(select(Alert)).all() == []

        history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == 1)
            .order_by(StatusHistory.id)
        ).all()
        assert [row.status for row in history] == ["inactive", "active", "inactive"]
        assert sum(1 for row in history if row.ended_at is None) == 1

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_stop_with_no_running_process_still_sets_inactive(
    client: TestClient, db_engine
) -> None:
    """stop works when no process is tracked (both active -> inactive and already inactive)."""
    # Make agent 2 active via heartbeat without starting via process_manager.
    assert (
        client.post(
            "/heartbeat",
            json={"name": "Data Analyzer", "status": "ok", "cpu": 20.0, "memory": 40.0},
        ).status_code
        == 200
    )

    res_active = client.post("/agents/2/stop")
    assert res_active.status_code == 200
    assert res_active.json() == {"id": 2, "name": "Data Analyzer", "status": "inactive"}
    assert status.is_stop_ignored(2) is True

    # Calling stop again when already inactive and untracked is safe and adds no extra row.
    res_inactive = client.post("/agents/2/stop")
    assert res_inactive.status_code == 200
    assert res_inactive.json() == {"id": 2, "name": "Data Analyzer", "status": "inactive"}

    with Session(db_engine) as session:
        history = session.exec(
            select(StatusHistory)
            .where(StatusHistory.agent_id == 2)
            .order_by(StatusHistory.id)
        ).all()
        assert [row.status for row in history] == ["inactive", "active", "inactive"]
        assert session.exec(select(Alert)).all() == []

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_restart_spawns_new_process_and_clears_stop_ignore(
    client: TestClient, db_engine
) -> None:
    """restart replaces the running process and clears any post-stop ignore window."""
    assert client.post("/agents/1/start").status_code == 200
    first_proc = process_manager._processes["Support Bot"]

    # Stop sets the stop-ignore window; restart immediately afterwards must clear it.
    assert client.post("/agents/1/stop").status_code == 200
    assert status.is_stop_ignored(1) is True

    res_restart = client.post("/agents/1/restart")
    assert res_restart.status_code == 200
    assert res_restart.json() == {"id": 1, "name": "Support Bot", "status": "inactive"}
    assert status.is_stop_ignored(1) is False
    assert process_manager.is_running("Support Bot") is True
    assert process_manager._processes["Support Bot"] is not first_proc
    assert first_proc.poll() is not None

    # Restart again while running also yields a brand-new process.
    second_proc = process_manager._processes["Support Bot"]
    res_restart2 = client.post("/agents/1/restart")
    assert res_restart2.status_code == 200
    assert process_manager._processes["Support Bot"] is not second_proc
    assert second_proc.poll() is not None

    # Heartbeat from the restarted process is accepted immediately.
    hb = client.post(
        "/heartbeat",
        json={"name": "Support Bot", "status": "ok", "cpu": 11.0, "memory": 22.0},
    )
    assert hb.status_code == 200
    assert hb.json() == {"status": "active"}

    assert client.post("/agents/1/stop").status_code == 200
    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True, [r.format_line() for r in results if not r.ok]


def test_lifespan_shutdown_stops_all_started_agents(db_engine) -> None:
    """Exiting the FastAPI lifespan stops all agent subprocesses via stop_all()."""
    with TestClient(app) as tc:
        assert tc.post("/agents/1/start").status_code == 200
        assert tc.post("/agents/2/start").status_code == 200
        pid1 = process_manager._processes["Support Bot"].pid
        pid2 = process_manager._processes["Data Analyzer"].pid
        assert process_manager.is_running("Support Bot") is True
        assert process_manager.is_running("Data Analyzer") is True

    assert process_manager.is_running("Support Bot") is False
    assert process_manager.is_running("Data Analyzer") is False
    assert not psutil.pid_exists(pid1)
    assert not psutil.pid_exists(pid2)
