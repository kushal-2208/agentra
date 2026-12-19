"""Pytest configuration and PostgreSQL test database isolation fixtures."""

from collections.abc import Generator
from typing import Any

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import SQLModel

from app import config, database, status, ws
from app.config import get_database_url
from app.database import (
    AGENTRA_DROP_ORDER,
    AGENTRA_TABLES,
    create_postgres_engine,
    format_db_connection_error,
)
from app.main import app


@pytest.fixture(scope="session")
def pg_test_engine() -> Generator[Engine, None, None]:
    """Create and validate an isolated PostgreSQL test engine using TEST_DATABASE_URL."""
    try:
        main_url = get_database_url(use_test=False)
        test_url = get_database_url(use_test=True)
    except RuntimeError as exc:
        pytest.exit(str(exc), returncode=1)

    main_parsed = make_url(main_url)
    test_parsed = make_url(test_url)

    main_db_name = main_parsed.database or ""
    test_db_name = test_parsed.database or ""

    if not test_db_name.endswith("_test") or test_db_name == main_db_name:
        pytest.exit(
            "Safety abort: TEST_DATABASE_URL database name must end in '_test' and "
            "differ from DATABASE_URL database name.",
            returncode=1,
        )

    test_engine = create_postgres_engine(test_url)
    try:
        with test_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        test_engine.dispose()
        pytest.exit(
            format_db_connection_error(test_url, exc, env_var="TEST_DATABASE_URL"),
            returncode=1,
        )

    SQLModel.metadata.drop_all(test_engine, tables=AGENTRA_DROP_ORDER)
    SQLModel.metadata.create_all(test_engine, tables=AGENTRA_TABLES)

    try:
        yield test_engine
    finally:
        test_engine.dispose()
        SQLModel.metadata.drop_all(test_engine, tables=AGENTRA_DROP_ORDER)
        test_engine.dispose()


@pytest.fixture(autouse=True)
def _isolate_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear Telegram credentials and block real Telegram API calls for every test."""
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "")

    real_post = requests.post

    def _guarded_post(url: str, *args: Any, **kwargs: Any) -> Any:
        if "api.telegram.org" in str(url):
            pytest.fail(
                "Blocked real Telegram API call in test; "
                "monkeypatch requests.post with a fake before calling Telegram."
            )
        return real_post(url, *args, **kwargs)

    monkeypatch.setattr(requests, "post", _guarded_post)


@pytest.fixture()
def db_engine(
    pg_test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Generator[Engine, None, None]:
    """Provide clean Agentra tables on the test database for each test function."""
    status._stopped_at.clear()
    status._checker_task = None
    ws.manager._connections.clear()
    monkeypatch.setattr(config, "CHECKER_ENABLED", False)
    SQLModel.metadata.drop_all(pg_test_engine, tables=AGENTRA_DROP_ORDER)
    SQLModel.metadata.create_all(pg_test_engine, tables=AGENTRA_TABLES)
    monkeypatch.setattr(database, "engine", pg_test_engine)
    yield pg_test_engine
    status._stopped_at.clear()
    status._checker_task = None
    ws.manager._connections.clear()
    pg_test_engine.dispose()


@pytest.fixture()
def client(db_engine: Engine) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient wired to the isolated PostgreSQL test database."""
    with TestClient(app) as test_client:
        yield test_client
