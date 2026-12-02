"""Alerts endpoints stub (Member 1)."""

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["alerts"])


@router.get("/alerts")
def list_alerts() -> list:
    """List all fault alerts ordered newest first (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 1)")


@router.post("/alerts/{id}/ack")
def acknowledge_alert(id: int) -> dict:
    """Acknowledge an alert by ID (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 1)")
