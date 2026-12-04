"""PostgreSQL database engine, connection checks, and short-lived session helpers."""

import sys
from collections.abc import Generator
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlmodel import Session, SQLModel, create_engine

from app import config
from app.models import Agent, Alert, StatusHistory

AGENTRA_TABLES = [Agent.__table__, StatusHistory.__table__, Alert.__table__]
AGENTRA_DROP_ORDER = [Alert.__table__, StatusHistory.__table__, Agent.__table__]


def format_db_connection_error(
    raw_url: str,
    exc: Exception,
    env_var: str = "DATABASE_URL",
) -> str:
    """Return a clear PostgreSQL connection error message without exposing credentials."""
    try:
        parsed = make_url(raw_url)
        host = parsed.host or "localhost"
        port = parsed.port or 5432
        db_name = parsed.database or "<unknown>"
        message = (
            f"Could not connect to PostgreSQL at {host}:{port}, database {db_name}. "
            f"Is the PostgreSQL service running? Check {env_var} in .env."
        )
    except ArgumentError:
        message = (
            f"Invalid PostgreSQL URL in {env_var} in .env. "
            "Hint: special characters in the password must be URL-encoded "
            "(@ as %40, : as %3A, / as %2F, # as %23, ? as %3F, % as %25)."
        )
        return message

    err_text = f"{exc} {getattr(exc, 'orig', '')}".lower()
    auth_markers = (
        "password authentication failed",
        "authentication failed",
        "fe_sendauth",
        "no password supplied",
        "28p01",
        "28000",
    )
    if any(marker in err_text for marker in auth_markers):
        message += (
            " Hint: special characters in the password must be URL-encoded "
            "(@ as %40, : as %3A, / as %2F, # as %23, ? as %3F, % as %25)."
        )
    return message


def create_postgres_engine(raw_url: str) -> Engine:
    """Create a SQLAlchemy PostgreSQL engine with tuned pool and connect timeout."""
    return create_engine(
        raw_url,
        pool_pre_ping=True,
        pool_size=config.DB_POOL_SIZE,
        max_overflow=config.DB_MAX_OVERFLOW,
        pool_timeout=config.DB_POOL_TIMEOUT,
        pool_recycle=config.DB_POOL_RECYCLE,
        connect_args={"connect_timeout": config.DB_CONNECT_TIMEOUT},
        echo=False,
    )


def _init_default_engine() -> Optional[Engine]:
    """Build the default engine at import time if DATABASE_URL looks parseable."""
    if not config.DATABASE_URL:
        return None
    try:
        return create_postgres_engine(config.DATABASE_URL)
    except ArgumentError:
        return None


engine: Optional[Engine] = _init_default_engine()


def verify_connection(
    target_engine: Optional[Engine] = None,
    raw_url: Optional[str] = None,
    env_var: str = "DATABASE_URL",
    *,
    print_error: bool = True,
) -> None:
    """Verify database connectivity or raise RuntimeError with a friendly message."""
    eng = target_engine or engine
    url_str = raw_url or config.DATABASE_URL
    if eng is None:
        friendly = format_db_connection_error(
            url_str,
            ArgumentError("Missing or invalid DATABASE_URL"),
            env_var=env_var,
        )
        if print_error:
            print(friendly, file=sys.stderr)
        raise RuntimeError(friendly) from None

    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        friendly = format_db_connection_error(url_str, exc, env_var=env_var)
        if print_error:
            print(friendly, file=sys.stderr)
        raise RuntimeError(friendly) from None


def create_db_and_tables(
    target_engine: Optional[Engine] = None,
    *,
    print_error: bool = True,
) -> None:
    """Verify connection and create Agentra tables if they do not exist yet."""
    eng = target_engine or engine
    if eng is None:
        friendly = format_db_connection_error(
            config.DATABASE_URL,
            ArgumentError("Missing or invalid DATABASE_URL"),
            env_var="DATABASE_URL",
        )
        if print_error:
            print(friendly, file=sys.stderr)
        raise RuntimeError(friendly) from None

    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        SQLModel.metadata.create_all(eng, tables=AGENTRA_TABLES)
    except (SQLAlchemyError, OSError) as exc:
        friendly = format_db_connection_error(
            config.DATABASE_URL, exc, env_var="DATABASE_URL"
        )
        if print_error:
            print(friendly, file=sys.stderr)
        raise RuntimeError(friendly) from None


def get_session() -> Generator[Session, None, None]:
    """Yield a short-lived SQLModel Session per request."""
    if engine is None:
        raise RuntimeError("Database engine is not initialized. Check DATABASE_URL.")
    with Session(engine) as session:
        yield session
