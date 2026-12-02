"""Agents listing endpoint (Member 1)."""

from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from app.database import get_session
from app.models import Agent, AgentRead, serialize_utc

router = APIRouter(tags=["agents"])


@router.get("/agents", response_model=list[AgentRead])
def list_agents(session: Session = Depends(get_session)) -> list[AgentRead]:
    """Return all registered agents ordered by ID with UTC 'Z' timestamps."""
    agents = session.exec(select(Agent).order_by(Agent.id)).all()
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
        )
        for agent in agents
    ]
