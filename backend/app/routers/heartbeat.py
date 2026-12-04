"""Heartbeat ingestion endpoint (Member 1)."""

from typing import Any
from fastapi import APIRouter, Body, Depends, HTTPException
from sqlmodel import Session

from app import status
from app.database import get_session
from app.models import ErrorResponse, HeartbeatRequest

router = APIRouter(tags=["agents"])

_HEARTBEAT_EXAMPLES = {
    "healthy": {
        "summary": "Healthy heartbeat",
        "description": "Normal 5-second heartbeat when the agent is operating cleanly.",
        "value": {
            "name": "Support Bot",
            "status": "ok",
            "cpu": 14.2,
            "memory": 42.1,
        },
    },
    "error": {
        "summary": "Error heartbeat",
        "description": "Reported when the agent's most recent LLM call failed.",
        "value": {
            "name": "Support Bot",
            "status": "error",
            "cpu": 48.5,
            "memory": 53.0,
            "error": "Rate limit reached (429)",
        },
    },
}


@router.post(
    "/heartbeat",
    summary="Ingest agent heartbeat",
    description=(
        "Accept a 5-second status and telemetry heartbeat from an agent runner, "
        "update status/history inside a row lock, and broadcast WebSocket events."
    ),
    responses={
        200: {"description": "Heartbeat processed (accepted or ignored during stop cooldown)."},
        404: {"description": "Unknown agent name.", "model": ErrorResponse},
        422: {"description": "Invalid heartbeat payload.", "model": ErrorResponse},
        503: {"description": "Database unavailable.", "model": ErrorResponse},
    },
)
async def receive_heartbeat(
    payload: HeartbeatRequest = Body(..., openapi_examples=_HEARTBEAT_EXAMPLES),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Ingest an agent heartbeat, update status/metrics, and emit live events."""
    result = await status.handle_heartbeat(session, payload)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Agent '{payload.name}' not found",
        )
    return result
