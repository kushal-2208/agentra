"""Read-only database invariant checker for Agentra PostgreSQL state."""

import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import Agent, Alert, StatusHistory  # noqa: E402


@dataclass
class InvariantResult:
    """Outcome of a single named data-integrity invariant check."""

    code: str
    description: str
    ok: bool
    violations: list[str]

    def format_line(self) -> str:
        """Return a single summary line with OK/FAIL and any agent/row violation details."""
        status_label = "OK" if self.ok else "FAIL"
        if self.ok:
            return f"[{self.code}] {status_label} - {self.description}"
        return f"[{self.code}] {status_label} - {self.description}: {'; '.join(self.violations)}"


def _utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC for reliable comparison."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def check_invariants(session: Session) -> list[InvariantResult]:
    """Verify all six Agentra relational data invariants on a read-only session."""
    agents = session.exec(select(Agent).order_by(Agent.id)).all()
    agent_by_id = {agent.id: agent for agent in agents if agent.id is not None}

    history_rows = session.exec(
        select(StatusHistory).order_by(
            StatusHistory.agent_id,
            StatusHistory.started_at,
            StatusHistory.id,
        )
    ).all()
    alerts = session.exec(select(Alert).order_by(Alert.id)).all()

    history_by_agent: dict[int, list[StatusHistory]] = defaultdict(list)
    for row in history_rows:
        history_by_agent[row.agent_id].append(row)

    alerts_by_agent: dict[int, list[Alert]] = defaultdict(list)
    for alert in alerts:
        alerts_by_agent[alert.agent_id].append(alert)

    # a) Every agent has exactly one open history row.
    v_a: list[str] = []
    for agent in agents:
        open_rows = [row for row in history_by_agent.get(agent.id, []) if row.ended_at is None]
        if len(open_rows) != 1:
            row_ids = [row.id for row in open_rows]
            v_a.append(
                f"agent '{agent.name}' (id={agent.id}) has {len(open_rows)} open history row(s) (ids={row_ids})"
            )
    for row in history_rows:
        if row.ended_at is None and row.agent_id not in agent_by_id:
            v_a.append(f"open history row id={row.id} references missing agent_id={row.agent_id}")

    # b) Agent's status equals the status of its open history row.
    v_b: list[str] = []
    for agent in agents:
        open_rows = [row for row in history_by_agent.get(agent.id, []) if row.ended_at is None]
        if len(open_rows) != 1:
            v_b.append(
                f"agent '{agent.name}' (id={agent.id}) status='{agent.status}' has {len(open_rows)} open history row(s)"
            )
        elif open_rows[0].status != agent.status:
            v_b.append(
                f"agent '{agent.name}' (id={agent.id}) status='{agent.status}' != open history id={open_rows[0].id} status='{open_rows[0].status}'"
            )

    # c) Per agent, history rows do not overlap, have no gaps, and ended_at >= started_at.
    v_c: list[str] = []
    for agent in agents:
        rows = history_by_agent.get(agent.id, [])
        for idx, row in enumerate(rows):
            if row.ended_at is not None and _utc(row.ended_at) < _utc(row.started_at):
                v_c.append(
                    f"agent '{agent.name}' (id={agent.id}) history row id={row.id} has ended_at before started_at"
                )
            if idx + 1 < len(rows):
                nxt = rows[idx + 1]
                if row.ended_at is None:
                    v_c.append(
                        f"agent '{agent.name}' (id={agent.id}) open history row id={row.id} precedes row id={nxt.id}"
                    )
                else:
                    end_utc = _utc(row.ended_at)
                    next_start_utc = _utc(nxt.started_at)
                    if end_utc > next_start_utc:
                        v_c.append(
                            f"agent '{agent.name}' (id={agent.id}) history row id={row.id} overlaps row id={nxt.id}"
                        )
                    elif end_utc < next_start_utc:
                        v_c.append(
                            f"agent '{agent.name}' (id={agent.id}) history row id={row.id} has a gap before row id={nxt.id}"
                        )

    # d) Per agent, number of fault history rows equals number of alerts.
    v_d: list[str] = []
    for agent in agents:
        fault_rows = [row for row in history_by_agent.get(agent.id, []) if row.status == "fault"]
        agent_alerts = alerts_by_agent.get(agent.id, [])
        if len(fault_rows) != len(agent_alerts):
            v_d.append(
                f"agent '{agent.name}' (id={agent.id}) has {len(fault_rows)} fault history row(s) "
                f"(ids={[r.id for r in fault_rows]}) vs {len(agent_alerts)} alert(s) "
                f"(ids={[a.id for a in agent_alerts]})"
            )

    # e) Per agent, error_count is not greater than the number of fault history rows.
    v_e: list[str] = []
    for agent in agents:
        fault_count = sum(1 for row in history_by_agent.get(agent.id, []) if row.status == "fault")
        if agent.error_count > fault_count or agent.error_count < 0:
            v_e.append(
                f"agent '{agent.name}' (id={agent.id}) has error_count={agent.error_count} vs {fault_count} fault history row(s)"
            )

    # f) Every alert refers to an existing agent.
    v_f: list[str] = []
    for alert in alerts:
        if alert.agent_id not in agent_by_id:
            v_f.append(f"alert id={alert.id} refers to missing agent_id={alert.agent_id}")

    return [
        InvariantResult("a", "Every agent has exactly one open history row", not v_a, v_a),
        InvariantResult("b", "Agent status matches its open history row", not v_b, v_b),
        InvariantResult("c", "History intervals are contiguous without overlaps or gaps", not v_c, v_c),
        InvariantResult("d", "Fault history count matches alert count per agent", not v_d, v_d),
        InvariantResult("e", "Agent error_count does not exceed fault history count", not v_e, v_e),
        InvariantResult("f", "Every alert refers to an existing agent", not v_f, v_f),
    ]


def run_invariants_check(
    target_engine: Optional[Engine] = None,
    *,
    print_output: bool = True,
) -> tuple[bool, list[InvariantResult]]:
    """Run all invariant checks against target_engine (or main DB) and print summary lines."""
    from app.config import get_database_url
    from app.database import create_postgres_engine

    owns_engine = target_engine is None
    if target_engine is None:
        raw_url = get_database_url(use_test=False)
        eng = create_postgres_engine(raw_url)
    else:
        eng = target_engine

    try:
        with Session(eng) as session:
            results = check_invariants(session)
        if print_output:
            for item in results:
                print(item.format_line())
        all_ok = all(item.ok for item in results)
        return all_ok, results
    finally:
        if owns_engine:
            eng.dispose()


def main() -> int:
    """CLI entrypoint checking Agentra database invariants (exit 0=OK, 1=FAIL)."""
    from app.config import get_database_url
    from app.database import format_db_connection_error

    try:
        raw_url = get_database_url(use_test=False)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    try:
        all_ok, _ = run_invariants_check()
        return 0 if all_ok else 1
    except (SQLAlchemyError, OSError) as exc:
        print(
            format_db_connection_error(raw_url, exc, env_var="DATABASE_URL"),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
