"""Status transition logic, stop cooldown tracking, and background timeout checker (Member 1)."""

from typing import Optional
from sqlmodel import Session

from app.models import Agent


async def set_status(
    session: Session,
    agent: Agent,
    new_status: str,
    reason: Optional[str] = None,
    count_error: bool = False,
) -> bool:
    """Update agent status, close/open history rows, create fault alerts, and broadcast events.

    Returns True if the agent's status actually changed, False otherwise.
    """
    raise NotImplementedError("Status transition logic is implemented by Member 1 in the next step.")


def mark_stopped(agent_id: int) -> None:
    """Record the stop timestamp for an agent so late heartbeats are ignored for 10 seconds."""
    raise NotImplementedError("Stop cooldown tracking is implemented by Member 1 in the next step.")


def clear_stopped(agent_id: int) -> None:
    """Clear the stop timestamp for an agent when started or restarted."""
    raise NotImplementedError("Stop cooldown tracking is implemented by Member 1 in the next step.")


def is_stop_ignored(agent_id: int) -> bool:
    """Return True if the agent is currently inside the 10-second post-stop ignore window."""
    raise NotImplementedError("Stop cooldown tracking is implemented by Member 1 in the next step.")


async def checker_loop() -> None:
    """Periodically check active agents every 5 seconds and mark timed-out agents as fault."""
    raise NotImplementedError("Background timeout checker is implemented by Member 1 in the next step.")


def start_checker() -> None:
    """Start the background asyncio task that monitors heartbeat timeouts."""
    raise NotImplementedError("Background timeout checker is implemented by Member 1 in the next step.")


async def stop_checker() -> None:
    """Cancel and await the background timeout checker task during shutdown."""
    raise NotImplementedError("Background timeout checker is implemented by Member 1 in the next step.")
