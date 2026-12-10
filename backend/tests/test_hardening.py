"""Tests for Phase 6 backend hardening: logging, errors, readiness, pool, config, OpenAPI, invariants."""

import asyncio
import io
import logging
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, InterfaceError, OperationalError
from sqlmodel import Session, select

from app import config, database, status
from app.database import (
    create_postgres_engine,
    format_db_connection_error,
    get_session,
    verify_connection,
)
from app.logging_config import RedactingFormatter, redact_secrets, setup_logging
from app.main import app
from app.models import Agent, Alert, StatusHistory, serialize_utc, utc_now
from app.seed import seed_initial_agents
from app.ws import ConnectionManager
from scripts.check_invariants import check_invariants, run_invariants_check


def test_redacting_formatter_scrubs_all_patterns_including_tracebacks() -> None:
    """RedactingFormatter masks URL passwords, Telegram tokens, Bearer tokens, and keys."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter())

    test_logger = logging.getLogger("agentra.test_redaction")
    orig_handlers = list(test_logger.handlers)
    orig_propagate = test_logger.propagate
    test_logger.handlers = [handler]
    test_logger.propagate = False
    test_logger.setLevel(logging.DEBUG)

    try:
        test_logger.info(
            "URL=postgresql+psycopg://fakeuser:FakePass%40123@127.0.0.1:5432/agentra "
            "TG=https://api.telegram.org/bot998877:FAKE_BOT_TOKEN/sendMessage "
            "AUTH='Bearer fake.jwt.token' "
            "QS=https://hook.local/?api_key=key123&token=tok456&secret=sec789 "
            'JSON={"apikey": "abc_key", "password": "plain_pw"}'
        )

        try:
            raise RuntimeError(
                "Boom at https://svcuser:TraceSecret@db.local:5432/agentra "
                "and https://api.telegram.org/bot112233:TRACE_TG/sendMessage "
                "Bearer trace.bearer.xyz token=trace_tok"
            )
        except RuntimeError:
            test_logger.exception("Caught failure")

        output = stream.getvalue()
    finally:
        test_logger.handlers = orig_handlers
        test_logger.propagate = orig_propagate

    assert redact_secrets("") == ""
    assert "FakePass%40123" not in output
    assert "FAKE_BOT_TOKEN" not in output
    assert "fake.jwt.token" not in output
    assert "key123" not in output
    assert "tok456" not in output
    assert "sec789" not in output
    assert "abc_key" not in output
    assert "plain_pw" not in output
    assert "TraceSecret" not in output
    assert "TRACE_TG" not in output
    assert "trace.bearer.xyz" not in output
    assert "trace_tok" not in output

    assert "postgresql+psycopg://fakeuser:***@127.0.0.1:5432/agentra" in output
    assert "https://api.telegram.org/bot***/sendMessage" in output
    assert "Bearer ***" in output
    assert "api_key=***" in output
    assert "token=***" in output
    assert "secret=***" in output
    assert '"apikey": "***"' in output
    assert '"password": "***"' in output
    assert "https://svcuser:***@db.local:5432/agentra" in output


def test_setup_logging_applies_to_root_and_uvicorn_loggers() -> None:
    """setup_logging honors LOG_LEVEL, defaults invalid/empty levels, and wraps uvicorn."""
    uv_err = logging.getLogger("uvicorn.error")
    uv_acc = logging.getLogger("uvicorn.access")
    uv_err_handler = logging.NullHandler()
    uv_acc_handler = logging.NullHandler()
    uv_err.addHandler(uv_err_handler)
    uv_acc.addHandler(uv_acc_handler)

    try:
        assert setup_logging("DEBUG") == logging.DEBUG
        assert setup_logging("") == logging.INFO
        assert setup_logging("NOT_A_LEVEL") == logging.INFO

        root = logging.getLogger()
        assert all(isinstance(h.formatter, RedactingFormatter) for h in root.handlers)
        assert isinstance(uv_err_handler.formatter, RedactingFormatter)
        assert isinstance(uv_acc_handler.formatter, RedactingFormatter)
    finally:
        uv_err.removeHandler(uv_err_handler)
        uv_acc.removeHandler(uv_acc_handler)
        setup_logging("INFO")


def test_unhandled_exception_returns_sanitized_500_and_logs_redacted(
    db_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unhandled RuntimeError returns 500 JSON without traceback and logs redacted error."""
    stream = io.StringIO()
    capture_handler = logging.StreamHandler(stream)
    capture_handler.setFormatter(RedactingFormatter())
    main_logger = logging.getLogger("app.main")
    main_logger.addHandler(capture_handler)

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Failed https://api.telegram.org/bot777:LEAKED_SECRET/sendMessage"
        )

    monkeypatch.setattr(status, "handle_heartbeat", boom)

    try:
        with TestClient(app, raise_server_exceptions=False) as tc:
            res = tc.post(
                "/heartbeat",
                json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
            )
        assert res.status_code == 500
        assert res.json() == {"detail": "Internal server error"}
        assert "Traceback" not in res.text
        assert "RuntimeError" not in res.text
        assert "LEAKED_SECRET" not in res.text

        logged = stream.getvalue()
        assert "Traceback" in logged
        assert "LEAKED_SECRET" not in logged
        assert "https://api.telegram.org/bot***/sendMessage" in logged
    finally:
        main_logger.removeHandler(capture_handler)


def test_database_unavailable_returns_503_with_retry_after_and_ws_unaffected(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """OperationalError/InterfaceError return 503 with Retry-After: 5 while /ws works."""

    class _FailingSession:
        def exec(self, *args: Any, **kwargs: Any) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))

    def _override_session():
        yield _FailingSession()

    with caplog.at_level(logging.WARNING, logger="app.main"):
        app.dependency_overrides[get_session] = _override_session
        try:
            res_hb = client.post(
                "/heartbeat",
                json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
            )
            assert res_hb.status_code == 503
            assert res_hb.json() == {"detail": "Database unavailable"}
            assert res_hb.headers.get("Retry-After") == "5"

            res_agents = client.get("/agents")
            assert res_agents.status_code == 503
            assert res_agents.json() == {"detail": "Database unavailable"}
            assert res_agents.headers.get("Retry-After") == "5"

            # Verify 503 handler logs warning without embedding any connection URL.
            assert any("Database unavailable" in rec.message for rec in caplog.records)
            assert all("postgresql" not in rec.message.lower() for rec in caplog.records)
        finally:
            app.dependency_overrides.pop(get_session, None)

        # Also verify InterfaceError triggers the same 503 handler.
        class _InterfaceFailSession:
            def exec(self, *args: Any, **kwargs: Any) -> Any:
                raise InterfaceError("SELECT 1", {}, Exception("closed"))

        def _override_interface_error():
            yield _InterfaceFailSession()

        app.dependency_overrides[get_session] = _override_interface_error
        try:
            res_if = client.get("/agents")
            assert res_if.status_code == 503
            assert res_if.headers.get("Retry-After") == "5"
        finally:
            app.dependency_overrides.pop(get_session, None)

    # Confirm 404, 422, 501, and WebSocket remain unaffected.
    assert client.post("/agents/9999/stop").status_code == 404
    assert client.get("/agents/1/history").status_code == 501
    assert client.post("/alerts/9999/ack").status_code == 404
    assert client.post("/heartbeat", json={"name": "Support Bot"}).status_code == 422

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text("ping")
        assert websocket.receive_json() == {"type": "pong"}


def test_health_ready_returns_200_when_up_and_503_when_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/health remains static ok; /health/ready checks SELECT 1 and returns 200 or 503."""
    live = client.get("/health")
    assert live.status_code == 200
    assert live.json() == {"status": "ok", "service": "agentra"}

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "database": "ok"}

    class _DownEngine:
        def connect(self) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr(database, "engine", _DownEngine())
    down_res = client.get("/health/ready")
    assert down_res.status_code == 503
    assert down_res.json() == {"status": "not_ready", "database": "unavailable"}

    monkeypatch.setattr(database, "engine", None)
    none_res = client.get("/health/ready")
    assert none_res.status_code == 503
    assert none_res.json() == {"status": "not_ready", "database": "unavailable"}


def test_database_pool_constants_and_error_formatting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Engine applies configured pool/connect timeout settings and formats errors safely."""
    eng = create_postgres_engine("postgresql+psycopg://fake:pw@127.0.0.1:5999/agentra")
    try:
        assert eng.pool.size() == config.DB_POOL_SIZE == 5
        assert eng.pool._max_overflow == config.DB_MAX_OVERFLOW == 5
        assert eng.pool._timeout == config.DB_POOL_TIMEOUT == 10
        assert eng.pool._recycle == config.DB_POOL_RECYCLE == 1800
        assert eng.pool._pre_ping is True
    finally:
        eng.dispose()

    bad_url_msg = format_db_connection_error("not a valid db url", ArgumentError("bad url"))
    assert "URL-encoded" in bad_url_msg
    assert "pw" not in bad_url_msg

    auth_msg = format_db_connection_error(
        "postgresql+psycopg://u:MySecret@localhost:5432/agentra",
        RuntimeError("password authentication failed for user"),
    )
    assert "localhost:5432" in auth_msg
    assert "URL-encoded" in auth_msg
    assert "MySecret" not in auth_msg

    monkeypatch.setattr(database, "engine", None)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        verify_connection(target_engine=None, raw_url="", print_error=False)

    assert config.mask_database_url("postgresql+psycopg://u:Secret@localhost:5432/agentra") == (
        "postgresql+psycopg://u:***@localhost:5432/agentra"
    )
    assert make_url(config.get_database_url(use_test=False)).database == "agentra"


def test_validate_settings_rules_and_clean_asgi_startup_failure(
    db_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """validate_settings enforces all rules cleanly without exposing secret values."""
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql+psycopg://u:Secret@localhost:5432/agentra")
    monkeypatch.setattr(config, "CHECK_INTERVAL", 5)
    monkeypatch.setattr(config, "HEARTBEAT_TIMEOUT", 15)
    monkeypatch.setattr(config, "STOP_IGNORE_SECONDS", 10)
    monkeypatch.setattr(config, "WS_SEND_TIMEOUT", 2.0)
    config.validate_settings()

    bad_cases = [
        ("DATABASE_URL", "", "DATABASE_URL"),
        ("CHECK_INTERVAL", 0, "CHECK_INTERVAL"),
        ("CHECK_INTERVAL", "abc", "CHECK_INTERVAL"),
        ("HEARTBEAT_TIMEOUT", 9, "HEARTBEAT_TIMEOUT"),
        ("HEARTBEAT_TIMEOUT", 5, "HEARTBEAT_TIMEOUT"),
        ("STOP_IGNORE_SECONDS", -1, "STOP_IGNORE_SECONDS"),
        ("STOP_IGNORE_SECONDS", 61, "STOP_IGNORE_SECONDS"),
        ("WS_SEND_TIMEOUT", 0.05, "WS_SEND_TIMEOUT"),
        ("WS_SEND_TIMEOUT", 30.5, "WS_SEND_TIMEOUT"),
    ]
    for attr, bad_val, expected_name in bad_cases:
        with monkeypatch.context() as mp:
            mp.setattr(config, attr, bad_val)
            with pytest.raises(config.SettingsError) as exc_info:
                config.validate_settings()
            msg = str(exc_info.value)
            assert expected_name in msg
            assert "Secret" not in msg

    # Verify AgentraAPI strips tracebacks from lifespan.startup.failed messages.
    monkeypatch.setattr(config, "CHECK_INTERVAL", 0)
    sent_messages: list[dict[str, Any]] = []

    async def _run_lifespan() -> None:
        events = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def _recv() -> dict[str, Any]:
            return next(events)

        async def _send(msg: dict[str, Any]) -> None:
            sent_messages.append(msg)

        with pytest.raises(RuntimeError, match="CHECK_INTERVAL"):
            await app({"type": "lifespan"}, _recv, _send)

    asyncio.run(_run_lifespan())
    failed_msgs = [m for m in sent_messages if m["type"] == "lifespan.startup.failed"]
    assert len(failed_msgs) == 1
    assert "CHECK_INTERVAL" in failed_msgs[0]["message"]
    assert "Traceback" not in failed_msgs[0]["message"]


def test_openapi_metadata_tags_summaries_stubs_and_example(client: TestClient) -> None:
    """/openapi.json includes required tags, summaries, /ws docs, 501/503, and example body."""
    app.openapi_schema = None
    res = client.get("/openapi.json")
    assert res.status_code == 200
    spec = res.json()

    assert spec["info"]["title"] == "Agentra API"
    assert spec["info"]["version"]
    assert "/ws" in spec["info"]["description"]
    assert "CONTRACT.md" in spec["info"]["description"]

    tag_names = [t["name"] for t in spec.get("tags", [])]
    assert tag_names == ["health", "agents", "alerts", "control", "history"]

    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            assert op.get("summary"), f"Missing summary for {method.upper()} {path}"
            assert op.get("description"), f"Missing description for {method.upper()} {path}"

    for control_path in [
        "/agents/{id}/start",
        "/agents/{id}/stop",
        "/agents/{id}/restart",
    ]:
        control_op = spec["paths"][control_path]["post"]
        assert "200" in control_op["responses"]
        assert "404" in control_op["responses"]
        assert "503" in control_op["responses"]
        assert "501" not in control_op["responses"]

    for stub_path, stub_method in [
        ("/agents/{id}/history", "get"),
    ]:
        stub_op = spec["paths"][stub_path][stub_method]
        assert "Implemented by Member 2" in stub_op["description"]
        assert "501" in stub_op["responses"]
        assert "503" in stub_op["responses"]

    assert "503" in spec["paths"]["/health/ready"]["get"]["responses"]
    assert "503" in spec["paths"]["/agents"]["get"]["responses"]
    assert "503" in spec["paths"]["/heartbeat"]["post"]["responses"]

    hb_schema = spec["components"]["schemas"]["HeartbeatRequest"]
    assert hb_schema["example"]["name"] == "Support Bot"
    assert hb_schema["example"]["status"] == "ok"


def test_invariant_checker_passes_clean_data_and_catches_each_failure(db_engine: Any) -> None:
    """check_invariants passes valid DB state and reports FAIL for invariants a through f."""
    with TestClient(app) as tc:
        assert tc.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 10.0, "memory": 20.0},
        ).status_code == 200
        assert tc.post(
            "/heartbeat",
            json={
                "name": "Support Bot",
                "status": "error",
                "cpu": 40.0,
                "memory": 50.0,
                "error": "oops",
            },
        ).status_code == 200
        assert tc.post(
            "/heartbeat",
            json={"name": "Support Bot", "status": "ok", "cpu": 15.0, "memory": 25.0},
        ).status_code == 200

    ok, results = run_invariants_check(db_engine, print_output=False)
    assert ok is True
    assert all(r.ok for r in results)

    # b) Mismatched agent.status vs open history row.
    with Session(db_engine) as session:
        bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        bot.status = "inactive"
        session.add(bot)
        session.commit()
        res_b = {r.code: r for r in check_invariants(session)}
        assert not res_b["b"].ok
        assert "Support Bot" in res_b["b"].format_line()
        bot.status = "active"
        session.add(bot)
        session.commit()

    # e) error_count > fault history rows; d) extra alert without fault row.
    with Session(db_engine) as session:
        da = session.exec(select(Agent).where(Agent.name == "Data Analyzer")).one()
        da.error_count = 2
        extra_alert = Alert(agent_id=da.id, message="Data Analyzer FAULT: manual")
        session.add(da)
        session.add(extra_alert)
        session.commit()
        res_de = {r.code: r for r in check_invariants(session)}
        assert not res_de["d"].ok
        assert not res_de["e"].ok
        assert "Data Analyzer" in res_de["d"].format_line()
        assert "Data Analyzer" in res_de["e"].format_line()
        session.delete(extra_alert)
        da.error_count = 0
        session.add(da)
        session.commit()

    # c) Overlapping history rows & gap between closed rows; a) missing open row.
    with Session(db_engine) as session:
        helper = session.exec(select(Agent).where(Agent.name == "Code Helper")).one()
        open_row = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == helper.id,
                StatusHistory.ended_at.is_(None),
            )
        ).one()
        t0 = open_row.started_at
        open_row.ended_at = t0 + timedelta(seconds=10)
        overlap = StatusHistory(
            agent_id=helper.id,
            status="active",
            started_at=t0 + timedelta(seconds=5),
            ended_at=t0 + timedelta(seconds=15),
        )
        session.add(open_row)
        session.add(overlap)
        session.commit()

        res_ac = {r.code: r for r in check_invariants(session)}
        assert not res_ac["a"].ok
        assert not res_ac["c"].ok
        assert "Code Helper" in res_ac["a"].format_line()
        assert "overlaps" in res_ac["c"].format_line()

    # f) Orphan alert referencing nonexistent agent_id tested with a lightweight read stub.
    fake_agent = Agent(id=1, name="Support Bot", description="d", status="inactive", error_count=0)
    fake_hist = StatusHistory(
        id=1,
        agent_id=1,
        status="inactive",
        started_at=utc_now(),
        ended_at=None,
    )
    orphan_alert = Alert(id=77, agent_id=999, message="Orphan FAULT: lost")

    class _FakeExec:
        def __init__(self, rows: list[Any]) -> None:
            self._rows = rows

        def all(self) -> list[Any]:
            return self._rows

    class _FakeSession:
        def __init__(self) -> None:
            self._calls = 0

        def exec(self, *args: Any, **kwargs: Any) -> _FakeExec:
            self._calls += 1
            if self._calls == 1:
                return _FakeExec([fake_agent])
            if self._calls == 2:
                return _FakeExec([fake_hist])
            return _FakeExec([orphan_alert])

    res_f = {r.code: r for r in check_invariants(_FakeSession())}  # type: ignore[arg-type]
    assert not res_f["f"].ok
    assert "999" in res_f["f"].format_line()


def test_uncovered_branches_in_status_ws_and_models(
    db_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise defensive edge branches in status.py, ws.py, and models.py."""
    seed_initial_agents()

    # models.py: naive datetime in serialize_utc and non-finite CPU in /heartbeat.
    naive_dt = datetime(2026, 12, 4, 10, 0, 0)
    assert serialize_utc(naive_dt) == "2026-12-04T10:00:00Z"

    with Session(db_engine) as session:
        bot = session.exec(select(Agent).where(Agent.name == "Support Bot")).one()
        with pytest.raises(ValueError, match="Invalid status"):
            asyncio.run(status.set_status(session, bot, "invalid_state"))

        # mark_if_stale returns False for unknown id and inactive agent.
        assert asyncio.run(status.mark_if_stale(9999)) is False
        assert asyncio.run(status.mark_if_stale(bot.id)) is False

        # _is_agent_stale returns False when active agent has no open history row.
        session.execute(
            text("DELETE FROM statushistory WHERE agent_id = :aid"),
            {"aid": bot.id},
        )
        bot.status = "active"
        bot.last_heartbeat = None
        session.add(bot)
        session.commit()
        assert status._is_agent_stale(session, bot, utc_now()) is False

    # status.start_checker idempotency when already running.
    async def _checker_idempotent() -> None:
        monkeypatch.setattr(config, "CHECK_INTERVAL", 5)
        t1 = status.start_checker()
        t2 = status.start_checker()
        assert t1 is t2
        await status.stop_checker()

    asyncio.run(_checker_idempotent())

    # ws.py: send_json unknown client, _safe_close without close(), and close TypeError/error.
    async def _ws_edges() -> None:
        mgr = ConnectionManager()

        class _NoCloseSocket:
            async def accept(self) -> None:
                pass

            async def send_text(self, payload: str) -> None:
                pass

        no_close = _NoCloseSocket()
        await mgr.send_json(no_close, {"type": "pong"})  # not registered -> no-op
        await mgr.connect(no_close)  # type: ignore[arg-type]
        await mgr.close_all(code=1001)
        assert mgr.active_count == 0

        class _ZeroArgCloseSocket:
            def __init__(self) -> None:
                self.closed = False

            async def accept(self) -> None:
                pass

            async def send_text(self, payload: str) -> None:
                pass

            async def close(self) -> None:
                self.closed = True
                raise RuntimeError("close failure")

        sock = _ZeroArgCloseSocket()
        await mgr.connect(sock)  # type: ignore[arg-type]
        await mgr.close_all(code=1001)
        assert sock.closed is True
        assert mgr.active_count == 0

    asyncio.run(_ws_edges())
