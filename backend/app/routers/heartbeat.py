"""Heartbeat ingestion endpoint stub (Member 1)."""

from typing import Optional
from fastapi import APIRouter, Body, HTTPException

from app.models import HeartbeatRequest

router = APIRouter(tags=["heartbeat"])


@router.post("/heartbeat")
def receive_heartbeat(payload: Optional[HeartbeatRequest] = Body(default=None)) -> dict:
    """Receive agent heartbeat metrics and status (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 1)")
