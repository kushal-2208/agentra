"""Read-only database state viewer for Agentra tables."""

import sys
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main() -> int:
    """Print agents, open history rows, last 10 history rows, and last 10 alerts."""
    try:
        from app.config import get_database_url
        from app.database import create_postgres_engine, format_db_connection_error
        from app.models import Agent, Alert, StatusHistory, serialize_utc

        db_url = get_database_url(use_test=False)
        engine = create_postgres_engine(db_url)
    except (RuntimeError, SQLAlchemyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    try:
        with Session(engine) as session:
            agents = session.exec(select(Agent).order_by(Agent.id)).all()
            agent_names = {a.id: a.name for a in agents}

            open_history = session.exec(
                select(StatusHistory)
                .where(StatusHistory.ended_at.is_(None))
                .order_by(StatusHistory.agent_id, StatusHistory.id)
            ).all()

            last_history = session.exec(
                select(StatusHistory).order_by(StatusHistory.id.desc()).limit(10)
            ).all()

            last_alerts = session.exec(
                select(Alert).order_by(Alert.id.desc()).limit(10)
            ).all()

        print("=== AGENTS ===")
        if not agents:
            print("(no agents)")
        for a in agents:
            hb = serialize_utc(a.last_heartbeat) or "null"
            print(
                f"id={a.id} | name={a.name} | status={a.status} | "
                f"cpu={a.cpu:.1f}% | mem={a.memory:.1f}% | "
                f"errors={a.error_count} | last_heartbeat={hb}"
            )

        print("\n=== OPEN HISTORY ROWS (ended_at IS NULL) ===")
        if not open_history:
            print("(none)")
        for row in open_history:
            name = agent_names.get(row.agent_id, f"#{row.agent_id}")
            print(
                f"id={row.id} | agent={name} | status={row.status} | "
                f"started_at={serialize_utc(row.started_at)} | ended_at=null"
            )

        print("\n=== LAST 10 HISTORY ROWS ===")
        if not last_history:
            print("(none)")
        for row in last_history:
            name = agent_names.get(row.agent_id, f"#{row.agent_id}")
            ended = serialize_utc(row.ended_at) or "null"
            print(
                f"id={row.id} | agent={name} | status={row.status} | "
                f"started_at={serialize_utc(row.started_at)} | ended_at={ended}"
            )

        print("\n=== LAST 10 ALERTS ===")
        if not last_alerts:
            print("(none)")
        for alert in last_alerts:
            name = agent_names.get(alert.agent_id, f"#{alert.agent_id}")
            print(
                f"id={alert.id} | agent={name} | ack={alert.acknowledged} | "
                f"created_at={serialize_utc(alert.created_at)} | message={alert.message}"
            )

        return 0
    except (SQLAlchemyError, OSError) as exc:
        print(
            format_db_connection_error(db_url, exc, env_var="DATABASE_URL"),
            file=sys.stderr,
        )
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
