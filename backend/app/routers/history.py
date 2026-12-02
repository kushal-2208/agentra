"""Agent status history endpoint stub (Member 2)."""

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["history"])


@router.get("/agents/{id}/history")
def get_agent_history(id: int) -> dict:
    """Return status history rows and uptime breakdown for an agent (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 2)")
