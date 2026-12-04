"""Agents listing endpoint (Member 1)."""

from fastapi import APIRouter, Depends
from sqlalchemy import and_
from sqlmodel import Session, select

from app.database import get_session
from app.models import Agent, AgentRead, ErrorResponse, StatusHistory, serialize_utc

router = APIRouter(tags=["agents"])


@router.get(
    "/agents",
    response_model=list[AgentRead],
    summary="List all agents",
    description="Return all monitored agents ordered by ID with UTC 'Z' timestamps.",
    responses={
        200: {"description": "Current list of monitored agents."},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
def list_agents(session: Session = Depends(get_session)) -> list[AgentRead]:
    """Return all registered agents ordered by ID with UTC 'Z' timestamps."""
    rows = session.exec(
        select(Agent, StatusHistory.started_at)
        .outerjoin(
            StatusHistory,
            and_(
                StatusHistory.agent_id == Agent.id,
                StatusHistory.ended_at.is_(None),
            ),
        )
        .order_by(Agent.id)
    ).all()
    return [
        AgentRead(
            id=agent.id,
            name=agent.name,
            description=agent.description,
            status=agent.status,
            cpu=agent.cpu,
            memory=agent.memory,
            error_count=agent.error_count,
            last_heartbeat=serialize_utc(agent.last_heartbeat),
            status_since=serialize_utc(started_at),
        )
        for agent, started_at in rows
    ]
