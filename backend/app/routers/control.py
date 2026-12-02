"""Agent subprocess control endpoints stub (Member 2)."""

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["control"])


@router.post("/agents/{id}/start")
def start_agent(id: int) -> dict:
    """Start an agent subprocess by agent ID (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 2)")


@router.post("/agents/{id}/stop")
def stop_agent(id: int) -> dict:
    """Stop an agent subprocess by agent ID (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 2)")


@router.post("/agents/{id}/restart")
def restart_agent(id: int) -> dict:
    """Restart an agent subprocess by agent ID (stub)."""
    raise HTTPException(status_code=501, detail="Not implemented yet (Member 2)")
