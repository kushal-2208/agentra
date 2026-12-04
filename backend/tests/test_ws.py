"""Tests for WebSocket /ws endpoint, ConnectionManager, and live event broadcasts."""

import asyncio
import json
import time
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from starlette.websockets import WebSocketDisconnect

from app import config, status, ws
from app.main import app, lifespan, websocket_endpoint
from app.models import Agent, utc_now
from app.seed import seed_initial_agents
from app.ws import ConnectionManager
from starlette.websockets import WebSocket, WebSocketDisconnect


class _FakeSocket:
    """Async WebSocket double for isolated ConnectionManager unit tests."""

    def __init__(
        self,
        *,
        fail_on_send: Exception | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self.accepted = False
        self.sent: list[str] = []
        self.closed_codes: list[int | None] = []
        self.fail_on_send = fail_on_send
        self.delay_seconds = delay_seconds
        self._in_send = False
        self.overlap_detected = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, payload: str) -> None:
        if self._in_send:
            self.overlap_detected = True
        self._in_send = True
        try:
            if self.delay_seconds > 0:
                await asyncio.sleep(self.delay_seconds)
            if self.fail_on_send is not None:
                raise self.fail_on_send
            self.sent.append(payload)
        finally:
            self._in_send = False

    async def close(self, code: int | None = None) -> None:
        self.closed_codes.append(code)


def _recv_until_pong(websocket: Any) -> list[dict[str, Any]]:
    """Flush queued server events by sending ping and collecting until pong arrives."""
    websocket.send_text("ping")
    collected: list[dict[str, Any]] = []
    while True:
        frame = websocket.receive_json()
        if frame.get("type") == "pong":
            return collected
        collected.append(frame)


def test_ws_ping_pong_and_ignored_frames(client: TestClient) -> None:
    """/ws answers 'ping' with {'type': 'pong'} and ignores unknown text/binary frames."""
    with client.websocket_connect("/ws") as websocket:
        assert ws.manager.active_count == 1
        websocket.send_text("ping")
        assert websocket.receive_json() == {"type": "pong"}

        websocket.send_text("hello")
        websocket.send_text('{"unknown": true}')
        websocket.send_bytes(b"\x00\x01\x02")

        websocket.send_text("ping")
        assert websocket.receive_json() == {"type": "pong"}

    assert ws.manager.active_count == 0


def test_ws_origin_validation(client: TestClient) -> None:
    """/ws allows configured origins and rejects unknown origins with close code 1008."""
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", headers={"Origin": "http://evil.example"}):
            pass
    assert exc_info.value.code == 1008
    assert ws.manager.active_count == 0

    for origin in config.ALLOWED_ORIGINS:
        with client.websocket_connect("/ws", headers={"Origin": origin}) as websocket:
            websocket.send_text("ping")
            assert websocket.receive_json() == {"type": "pong"}
    assert ws.manager.active_count == 0


def test_ws_heartbeat_event_shapes_and_order(client: TestClient) -> None:
    """Heartbeats emit status -> alert -> metrics with exact required shapes."""
    with client.websocket_connect("/ws") as websocket:
        # 1. inactive -> active: status then metrics.
        resp1 = client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 12.5, "memory": 41.0},
        )
        assert resp1.status_code == 200
        events1 = _recv_until_pong(websocket)
        assert [e["type"] for e in events1] == ["status", "metrics"]

        agents_by_id = {a["id"]: a for a in client.get("/agents").json()}
        bot = agents_by_id[events1[0]["agent_id"]]

        assert set(events1[0].keys()) == {
            "type",
            "agent_id",
            "agent",
            "old_status",
            "status",
            "status_since",
        }
        assert events1[0]["agent"] == "Support Bot"
        assert events1[0]["old_status"] == "inactive"
        assert events1[0]["status"] == "active"
        assert events1[0]["status_since"].endswith("Z")
        assert events1[0]["status_since"] == bot["status_since"]

        assert set(events1[1].keys()) == {
            "type",
            "agent_id",
            "agent",
            "cpu",
            "memory",
            "error_count",
            "last_heartbeat",
        }
        assert events1[1]["cpu"] == 12.5
        assert events1[1]["memory"] == 41.0
        assert events1[1]["error_count"] == 0
        assert events1[1]["last_heartbeat"].endswith("Z")

        # 2. active -> active: metrics only.
        resp2 = client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 18.0, "memory": 43.0},
        )
        assert resp2.status_code == 200
        events2 = _recv_until_pong(websocket)
        assert [e["type"] for e in events2] == ["metrics"]
        assert events2[0]["cpu"] == 18.0

        # 3. active -> fault: status, then alert, then metrics.
        resp3 = client.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "error",
                "cpu": 64.0,
                "memory": 55.0,
                "error": "rate limit",
            },
        )
        assert resp3.status_code == 200
        events3 = _recv_until_pong(websocket)
        assert [e["type"] for e in events3] == ["status", "alert", "metrics"]

        assert events3[0]["old_status"] == "active"
        assert events3[0]["status"] == "fault"
        assert events3[0]["status_since"].endswith("Z")

        latest_alert = client.get("/alerts").json()[0]
        assert set(events3[1].keys()) == {
            "type",
            "id",
            "agent_id",
            "agent",
            "message",
            "created_at",
            "acknowledged",
        }
        assert events3[1]["id"] == latest_alert["id"]
        assert events3[1]["agent"] == "Support Bot"
        assert events3[1]["message"] == "Support Bot FAULT: rate limit"
        assert events3[1]["created_at"].endswith("Z")
        assert events3[1]["acknowledged"] is False

        assert events3[2]["error_count"] == 1

        # 4. fault -> active recovery: status then metrics.
        resp4 = client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 20.0, "memory": 40.0},
        )
        assert resp4.status_code == 200
        events4 = _recv_until_pong(websocket)
        assert [e["type"] for e in events4] == ["status", "metrics"]
        assert events4[0]["old_status"] == "fault"
        assert events4[0]["status"] == "active"
        assert events4[1]["error_count"] == 1


def test_ws_rejected_and_ignored_heartbeats_emit_nothing(client: TestClient) -> None:
    """Unknown (404), invalid (422), and stop-ignored heartbeats emit no WS events."""
    with client.websocket_connect("/ws") as websocket:
        resp_ok = client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 30.0},
        )
        assert resp_ok.status_code == 200
        assert [e["type"] for e in _recv_until_pong(websocket)] == ["status", "metrics"]

        assert client.post(
            "/heartbeat",
            json={"name": "Missing Bot", "status": "ok", "cpu": 10.0, "memory": 30.0},
        ).status_code == 404
        assert _recv_until_pong(websocket) == []

        assert client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 150.0, "memory": 30.0},
        ).status_code == 422
        assert _recv_until_pong(websocket) == []

        bot_id = next(
            a["id"] for a in client.get("/agents").json() if a["name"] == "Support Bot"
        )
        status.mark_stopped(bot_id)
        ignored = client.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 11.0, "memory": 31.0},
        )
        assert ignored.status_code == 200
        assert ignored.json() == {"ok": True, "status": "ignored"}
        assert _recv_until_pong(websocket) == []


def test_ws_multi_client_broadcast_and_disconnect(client: TestClient) -> None:
    """Multiple clients receive the same events and disconnecting one leaves others live."""
    with client.websocket_connect("/ws") as ws1:
        with client.websocket_connect("/ws") as ws2:
            assert ws.manager.active_count == 2
            resp = client.post(
                "/heartbeat",
                json={"name": "Data Analyzer", "status": "ok", "cpu": 25.0, "memory": 50.0},
            )
            assert resp.status_code == 200
            events1 = _recv_until_pong(ws1)
            events2 = _recv_until_pong(ws2)
            assert [e["type"] for e in events1] == ["status", "metrics"]
            assert events1 == events2

        assert ws.manager.active_count == 1
        resp2 = client.post(
            "/heartbeat",
            json={"name": "Code Helper", "status": "ok", "cpu": 15.0, "memory": 35.0},
        )
        assert resp2.status_code == 200
        events_remaining = _recv_until_pong(ws1)
        assert [e["type"] for e in events_remaining] == ["status", "metrics"]
        assert events_remaining[0]["agent"] == "Code Helper"

    assert ws.manager.active_count == 0


def test_connection_manager_zero_failing_timeout_locking_and_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ConnectionManager handles 0 clients, errors, slow timeouts, locks, and 50 disconnects."""
    monkeypatch.setattr(config, "WS_SEND_TIMEOUT", 0.05)

    async def _scenario() -> None:
        mgr = ConnectionManager()

        # Zero clients: silent no-op.
        await mgr.broadcast({"type": "status", "agent_id": 1, "agent": "Support Bot"})
        assert mgr.active_count == 0

        # Failing client does not block healthy client and is pruned.
        healthy = _FakeSocket()
        broken = _FakeSocket(fail_on_send=RuntimeError("socket write error"))
        await mgr.connect(healthy)
        await mgr.connect(broken)
        await mgr.broadcast({"type": "metrics", "agent_id": 1, "agent": "Support Bot"})
        assert len(healthy.sent) == 1
        assert broken.closed_codes == [1001]
        assert mgr.active_count == 1

        # Slow client times out quickly at WS_SEND_TIMEOUT without stalling healthy client.
        slow = _FakeSocket(delay_seconds=1.0)
        await mgr.connect(slow)
        started = time.monotonic()
        await mgr.broadcast({"type": "alert", "id": 1})
        elapsed = time.monotonic() - started
        assert elapsed < 0.5
        assert len(healthy.sent) == 2
        assert slow.closed_codes == [1001]
        assert mgr.active_count == 1
        mgr.disconnect(healthy)
        assert mgr.active_count == 0

        # 50 clients under concurrent broadcasts: serialized per socket and zero leaks.
        clients = [_FakeSocket(delay_seconds=0.002) for _ in range(50)]
        for sock in clients:
            await mgr.connect(sock)
        assert mgr.active_count == 50

        await asyncio.gather(*(mgr.broadcast({"seq": i}) for i in range(5)))
        for sock in clients:
            assert not sock.overlap_detected
            assert [json.loads(item)["seq"] for item in sock.sent] == [0, 1, 2, 3, 4]

        await mgr.close_all(code=1001)
        assert mgr.active_count == 0
        for sock in clients:
            assert sock.closed_codes == [1001]

    asyncio.run(_scenario())


def test_checker_fault_and_startup_reset_ws_events(db_engine: Any) -> None:
    """Checker timeout emits status then alert; startup reset emits nothing."""
    seed_initial_agents()
    stale_time = utc_now() - timedelta(seconds=config.HEARTBEAT_TIMEOUT + 30)

    async def _scenario() -> None:
        with Session(db_engine) as session:
            bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
            await status.set_status(session, bot, "active", _now=stale_time, _broadcast=False)
            bot.last_heartbeat = stale_time
            session.commit()

        sock = _FakeSocket()
        await ws.manager.connect(sock)
        try:
            changed = await status.check_once()
            assert changed == ["Support Bot"]
            events = [json.loads(raw) for raw in sock.sent]
            assert [e["type"] for e in events] == ["status", "alert"]
            assert events[0]["old_status"] == "active"
            assert events[0]["status"] == "fault"
            assert events[0]["status_since"].endswith("Z")
            assert events[1]["message"] == "Support Bot FAULT: heartbeat lost"
            assert events[1]["acknowledged"] is False

            sock.sent.clear()
            reset_count = await status.reset_agents_on_startup()
            assert reset_count == 1
            assert sock.sent == []
        finally:
            ws.manager.disconnect(sock)

    asyncio.run(_scenario())


def test_live_checker_loop_broadcasts_to_real_ws_client(
    db_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real background checker task inside FastAPI lifespan broadcasts fault to /ws."""
    monkeypatch.setattr(config, "CHECKER_ENABLED", True)
    monkeypatch.setattr(config, "CHECK_INTERVAL", 1)
    monkeypatch.setattr(config, "HEARTBEAT_TIMEOUT", 1)
    # Accelerated test clock below production startup range check.
    monkeypatch.setattr(config, "validate_settings", lambda: None)

    with TestClient(app) as tc:
        with tc.websocket_connect("/ws") as websocket:
            resp = tc.post(
                "/heartbeat",
                json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
            )
            assert resp.status_code == 200
            initial = _recv_until_pong(websocket)
            assert [e["type"] for e in initial] == ["status", "metrics"]

            events: list[dict[str, Any]] = []
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                time.sleep(0.3)
                events.extend(_recv_until_pong(websocket))
                if any(e.get("type") == "alert" for e in events):
                    break

            assert [e["type"] for e in events] == ["status", "alert"]
            assert events[0]["status"] == "fault"
            assert events[1]["message"] == "Support Bot FAULT: heartbeat lost"
            assert events[1]["acknowledged"] is False


def test_shutdown_closes_open_websocket_with_1001(
    db_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """App lifespan shutdown closes active /ws clients with code 1001 and stops checker cleanly."""
    monkeypatch.setattr(config, "CHECKER_ENABLED", True)
    monkeypatch.setattr(config, "CHECK_INTERVAL", 60)

    async def _scenario() -> None:
        recv_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        send_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": "/ws",
            "raw_path": b"/ws",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
            "subprotocols": [],
        }
        websocket = WebSocket(scope, receive=recv_q.get, send=send_q.put)
        await recv_q.put({"type": "websocket.connect"})

        async with lifespan(app):
            ws_task = asyncio.create_task(websocket_endpoint(websocket))
            accept_msg = await send_q.get()
            assert accept_msg["type"] == "websocket.accept"
            assert ws.manager.active_count == 1

            await recv_q.put({"type": "websocket.receive", "text": "ping"})
            pong_msg = await send_q.get()
            assert json.loads(pong_msg["text"]) == {"type": "pong"}

        assert ws.manager.active_count == 0
        assert status._checker_task is None
        close_msg = await send_q.get()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 1001

        await recv_q.put({"type": "websocket.disconnect", "code": 1001})
        await asyncio.wait_for(ws_task, timeout=2.0)

    asyncio.run(_scenario())
