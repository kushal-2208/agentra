"""Safely drop, recreate, and re-seed only Agentra tables in the main PostgreSQL database."""

import argparse
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import SQLModel

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main() -> int:
    """Drop Agentra tables on a local PostgreSQL DB, recreate them, and seed defaults."""
    parser = argparse.ArgumentParser(
        description="Reset Agentra tables in the main PostgreSQL database."
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip typing the database name to confirm.",
    )
    args = parser.parse_args()

    try:
        from app.config import get_database_url
        from app.database import (
            AGENTRA_DROP_ORDER,
            AGENTRA_TABLES,
            create_postgres_engine,
            format_db_connection_error,
        )
        from app.seed import seed_initial_agents

        db_url = get_database_url(use_test=False)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    parsed = make_url(db_url)
    host = (parsed.host or "").lower()
    port = parsed.port or 5432
    db_name = parsed.database or ""

    if host not in {"localhost", "127.0.0.1"}:
        print(
            f"Refusing to reset database: host '{host or '<empty>'}' is not localhost or 127.0.0.1.",
            file=sys.stderr,
        )
        return 1

    if not db_name:
        print(
            "Refusing to reset database: DATABASE_URL has no database name.",
            file=sys.stderr,
        )
        return 1

    if not args.yes:
        print(
            f"WARNING: This will drop and recreate Agentra tables (alert, statushistory, agent) "
            f"in database '{db_name}' on {host}:{port}."
        )
        typed = input(f"Type the database name '{db_name}' to confirm: ")
        if typed.strip() != db_name:
            print("Confirmation did not match. Reset aborted.", file=sys.stderr)
            return 1

    eng = create_postgres_engine(db_url)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))

        SQLModel.metadata.drop_all(eng, tables=AGENTRA_DROP_ORDER)
        SQLModel.metadata.create_all(eng, tables=AGENTRA_TABLES)
        created = seed_initial_agents(eng)
        print(
            f"Database '{db_name}' reset complete: Agentra tables recreated and "
            f"{created} default agents seeded."
        )
        return 0
    except (SQLAlchemyError, OSError) as exc:
        print(
            format_db_connection_error(db_url, exc, env_var="DATABASE_URL"),
            file=sys.stderr,
        )
        return 1
    finally:
        eng.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
