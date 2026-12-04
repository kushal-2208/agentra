"""Alerts listing and acknowledgement endpoints (Member 1)."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import update
from sqlmodel import Session, select

from app.database import get_session
from app.models import (
    Agent,
    Alert,
    AlertAckAllResponse,
    AlertAckResponse,
    AlertRead,
    ErrorResponse,
    serialize_utc,
)

router = APIRouter(tags=["alerts"])


def _to_alert_read(alert: Alert, agent_name: str) -> AlertRead:
    """Convert an Alert ORM row and joined agent name into AlertRead."""
    return AlertRead(
        id=alert.id,
        agent_id=alert.agent_id,
        agent=agent_name,
        message=alert.message,
        created_at=serialize_utc(alert.created_at),
        acknowledged=alert.acknowledged,
    )


@router.get(
    "/alerts",
    response_model=list[AlertRead],
    summary="List fault alerts",
    description="Return fault alerts newest first with optional acknowledgement, agent, and limit filters.",
    responses={
        200: {"description": "Filtered list of fault alerts."},
        422: {"description": "Invalid query parameter.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
def list_alerts(
    acknowledged: Optional[bool] = Query(default=None),
    agent_id: Optional[int] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> list[AlertRead]:
    """List fault alerts newest first with optional status, agent, and limit filters."""
    stmt = select(Alert, Agent.name).join(Agent, Alert.agent_id == Agent.id)
    if acknowledged is not None:
        stmt = stmt.where(Alert.acknowledged == acknowledged)
    if agent_id is not None:
        stmt = stmt.where(Alert.agent_id == agent_id)
    stmt = stmt.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit)

    rows = session.exec(stmt).all()
    return [_to_alert_read(alert, agent_name) for alert, agent_name in rows]


@router.post(
    "/alerts/ack-all",
    response_model=AlertAckAllResponse,
    summary="Acknowledge all alerts",
    description="Acknowledge every unacknowledged fault alert in a single database update.",
    responses={
        200: {"description": "Count of newly acknowledged alerts."},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
def acknowledge_all_alerts(
    session: Session = Depends(get_session),
) -> AlertAckAllResponse:
    """Acknowledge all unacknowledged alerts in a single database update."""
    result = session.execute(
        update(Alert)
        .where(Alert.acknowledged.is_(False))
        .values(acknowledged=True)
    )
    session.commit()
    return AlertAckAllResponse(ok=True, acknowledged=result.rowcount or 0)


@router.post(
    "/alerts/{id}/ack",
    response_model=AlertAckResponse,
    summary="Acknowledge single alert",
    description="Idempotently mark an alert as acknowledged without changing agent status or history.",
    responses={
        200: {"description": "Alert acknowledged (or already acknowledged)."},
        404: {"description": "Alert ID not found.", "model": ErrorResponse},
        422: {"description": "Invalid alert ID.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
def acknowledge_alert(
    id: int,
    session: Session = Depends(get_session),
) -> AlertAckResponse:
    """Idempotently acknowledge an alert by ID without changing agent status or history."""
    row = session.exec(
        select(Alert, Agent.name)
        .join(Agent, Alert.agent_id == Agent.id)
        .where(Alert.id == id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Alert {id} not found")

    alert, agent_name = row
    if not alert.acknowledged:
        alert.acknowledged = True
        session.add(alert)
        session.commit()
        session.refresh(alert)

    return AlertAckResponse(ok=True, alert=_to_alert_read(alert, agent_name))
