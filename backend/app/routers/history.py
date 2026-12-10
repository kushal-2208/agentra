"""Agent status history and uptime endpoint."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.database import get_session
from app.models import (
    Agent,
    ErrorResponse,
    HistoryResponse,
    HistoryRowRead,
    StatusHistory,
    serialize_utc,
    utc_now,
)

router = APIRouter(tags=["history"])

_STATUS_KEYS = ("active", "fault", "inactive")


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@router.get(
    "/agents/{id}/history",
    response_model=HistoryResponse,
    summary="Get agent status history",
    description=(
        "Return all status history intervals for `{id}` ordered newest first, "
        "aggregated seconds per status (`active`, `fault`, `inactive`), and "
        "uptime percentage."
    ),
    responses={
        200: {"description": "Status history rows and uptime breakdown for the agent."},
        404: {"description": "Agent not found.", "model": ErrorResponse},
        422: {"description": "Invalid agent ID.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
def get_agent_history(
    id: int,
    session: Annotated[Session, Depends(get_session)],
) -> HistoryResponse:
    """Return status history rows, seconds per status, and uptime percentage for an agent."""
    agent = session.get(Agent, id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Agent {id} not found")

    history_rows = session.exec(
        select(StatusHistory)
        .where(StatusHistory.agent_id == id)
        .order_by(StatusHistory.started_at.desc(), StatusHistory.id.desc())
    ).all()

    now = _ensure_utc(utc_now())
    raw_seconds: dict[str, float] = {key: 0.0 for key in _STATUS_KEYS}
    serialized_rows: list[HistoryRowRead] = []

    for row in history_rows:
        start_utc = _ensure_utc(row.started_at)
        end_utc = _ensure_utc(row.ended_at) if row.ended_at is not None else now
        duration_seconds = max(0.0, (end_utc - start_utc).total_seconds())
        if row.status in raw_seconds:
            raw_seconds[row.status] += duration_seconds

        serialized_rows.append(
            HistoryRowRead(
                id=row.id,
                status=row.status,
                started_at=serialize_utc(row.started_at) or "",
                ended_at=serialize_utc(row.ended_at),
            )
        )

    seconds_by_status = {key: round(raw_seconds[key], 2) for key in _STATUS_KEYS}
    total_seconds = sum(seconds_by_status.values())
    uptime_percent = (
        round((seconds_by_status["active"] / total_seconds) * 100, 2)
        if total_seconds > 0
        else 0.0
    )

    return HistoryResponse(
        rows=serialized_rows,
        seconds_by_status=seconds_by_status,
        uptime_percent=uptime_percent,
    )
