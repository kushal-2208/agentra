"""Agent subprocess lifecycle manager stub (implemented by Member 2)."""

from typing import Optional


def start(agent_name: str) -> Optional[int]:
    """Start an agent subprocess and return its PID (stub until Member 2 implements it)."""
    return None


def stop(agent_name: str) -> bool:
    """Stop a running agent subprocess (stub until Member 2 implements it)."""
    return False


def restart(agent_name: str) -> Optional[int]:
    """Restart an agent subprocess and return its new PID (stub until Member 2 implements it)."""
    return None


def stop_all() -> None:
    """Terminate all agent subprocesses started by this backend.

    Safe to call when no agent processes are running.
    """
    return None
