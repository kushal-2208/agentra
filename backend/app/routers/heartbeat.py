"""Heartbeat ingestion endpoint (Member 1)."""

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from app import status
from app.database import get_session
from app.models import HeartbeatRequest

router = APIRouter(tags=["heartbeat"])


@router.post("/heartbeat")
async def receive_heartbeat(
    payload: HeartbeatRequest,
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
