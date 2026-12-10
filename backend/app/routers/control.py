"""Agent subprocess control endpoints (start, stop, restart)."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from app import process_manager, status
from app.database import get_session
from app.models import Agent, AgentControlResponse, ErrorResponse

router = APIRouter(tags=["control"])


def _get_agent_or_404(session: Session, agent_id: int) -> Agent:
    """Return the Agent row for agent_id or raise HTTP 404."""
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    return agent


@router.post(
    "/agents/{id}/start",
    response_model=AgentControlResponse,
    summary="Start agent subprocess",
    description=(
        "Clear any post-stop ignore window and start the subprocess for `{id}` "
        "if not already running, returning the current database status."
    ),
    responses={
        200: {"description": "Agent start processed; returns current DB status."},
        404: {"description": "Agent not found.", "model": ErrorResponse},
        422: {"description": "Invalid agent ID.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
async def start_agent(
    id: int,
    session: Annotated[Session, Depends(get_session)],
) -> AgentControlResponse:
    """Clear stop cooldown and start the agent subprocess for agent ID."""
    agent = _get_agent_or_404(session, id)
    status.clear_stopped(agent.id)
    await asyncio.to_thread(process_manager.start, agent.name)
    return AgentControlResponse(id=agent.id, name=agent.name, status=agent.status)


@router.post(
    "/agents/{id}/stop",
    response_model=AgentControlResponse,
    summary="Stop agent subprocess",
    description=(
        "Stop any running subprocess for `{id}`, activate the post-stop heartbeat "
        "ignore window, and set the agent status to `inactive` without creating an alert."
    ),
    responses={
        200: {"description": "Agent stopped and marked inactive."},
        404: {"description": "Agent not found.", "model": ErrorResponse},
        422: {"description": "Invalid agent ID.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
async def stop_agent(
    id: int,
    session: Annotated[Session, Depends(get_session)],
) -> AgentControlResponse:
    """Stop the subprocess for agent ID, mark stopped, and set status to inactive."""
    agent = _get_agent_or_404(session, id)
    await asyncio.to_thread(process_manager.stop, agent.name)
    status.mark_stopped(agent.id)
    await status.set_status(
        session,
        agent,
        "inactive",
        reason="stopped by user",
        count_error=False,
    )
    return AgentControlResponse(id=agent.id, name=agent.name, status=agent.status)


@router.post(
    "/agents/{id}/restart",
    response_model=AgentControlResponse,
    summary="Restart agent subprocess",
    description=(
        "Clear any post-stop ignore window, stop any running subprocess for `{id}`, "
        "and start a fresh subprocess."
    ),
    responses={
        200: {"description": "Agent restart processed; returns current DB status."},
        404: {"description": "Agent not found.", "model": ErrorResponse},
        422: {"description": "Invalid agent ID.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
async def restart_agent(
    id: int,
    session: Annotated[Session, Depends(get_session)],
) -> AgentControlResponse:
    """Clear stop cooldown, stop any running subprocess, and start a fresh one."""
    agent = _get_agent_or_404(session, id)
    status.clear_stopped(agent.id)
    await asyncio.to_thread(process_manager.restart, agent.name)
    return AgentControlResponse(id=agent.id, name=agent.name, status=agent.status)
