"""Verify connectivity to the Agentra PostgreSQL database without exposing credentials."""

import argparse
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main() -> int:
    """Connect to PostgreSQL and print version, database, user, host, and port."""
    parser = argparse.ArgumentParser(
        description="Check PostgreSQL connectivity for Agentra."
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Use TEST_DATABASE_URL instead of DATABASE_URL.",
    )
    args = parser.parse_args()

    env_var = "TEST_DATABASE_URL" if args.test else "DATABASE_URL"

    try:
        from app.config import get_database_url
        from app.database import create_postgres_engine, format_db_connection_error

        raw_url = get_database_url(use_test=args.test)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    parsed = make_url(raw_url)
    host = parsed.host or "localhost"
    port = parsed.port or 5432

    eng = create_postgres_engine(raw_url)
    try:
        with eng.connect() as conn:
            version = conn.execute(text("SELECT version()")).scalar_one()
            row = conn.execute(
                text("SELECT current_database(), current_user")
            ).one()
            current_db, current_user = row[0], row[1]

        print(f"PostgreSQL version: {version}")
        print(f"Database: {current_db}")
        print(f"User: {current_user}")
        print(f"Host: {host}")
        print(f"Port: {port}")
        return 0
    except (SQLAlchemyError, OSError) as exc:
        print(
            format_db_connection_error(raw_url, exc, env_var=env_var),
            file=sys.stderr,
        )
        return 1
    finally:
        eng.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
