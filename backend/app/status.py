"""Status transition logic, stop cooldown tracking, and heartbeat handling (Member 1)."""

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session, select

from app import config, notifier, ws
from app.models import Agent, Alert, HeartbeatRequest, StatusHistory, serialize_utc, utc_now

logger = logging.getLogger("agentra.status")

VALID_STATUSES = {"active", "fault", "inactive"}

_stop_lock = threading.Lock()
_stopped_at: dict[int, float] = {}


def mark_stopped(agent_id: int) -> None:
    """Record the stop timestamp for an agent so late heartbeats are ignored for STOP_IGNORE_SECONDS."""
    with _stop_lock:
        _stopped_at[agent_id] = time.monotonic()


def clear_stopped(agent_id: int) -> None:
    """Clear the stop timestamp for an agent when started or restarted."""
    with _stop_lock:
        _stopped_at.pop(agent_id, None)


def is_stop_ignored(agent_id: int) -> bool:
    """Return True if the agent is currently inside the post-stop ignore window."""
    with _stop_lock:
        stopped_ts = _stopped_at.get(agent_id)
        if stopped_ts is None:
            return False
        if (time.monotonic() - stopped_ts) < config.STOP_IGNORE_SECONDS:
            return True
        _stopped_at.pop(agent_id, None)
        return False


async def set_status(
    session: Session,
    agent: Agent,
    new_status: str,
    reason: Optional[str] = None,
    count_error: bool = False,
    *,
    _already_locked: bool = False,
    _now: Optional[datetime] = None,
) -> bool:
    """Update agent status, close/open history rows, create fault alerts, and emit events.

    All database changes commit together in one transaction before any notifier or
    WebSocket side effects run. Returns True if status actually changed, False otherwise.
    """
    if new_status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{new_status}'. Must be one of {sorted(VALID_STATUSES)}.")

    if not _already_locked:
        # Lock the row via SELECT ... FOR UPDATE and refresh attributes from DB.
        agent = session.exec(
            select(Agent)
            .where(Agent.id == agent.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()

    now = _now or utc_now()
    old_status = agent.status
    changed = old_status != new_status
    created_alert: Optional[Alert] = None

    if changed:
        open_history = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == agent.id,
                StatusHistory.ended_at.is_(None),
            )
        ).first()
        if open_history is not None:
            open_history.ended_at = now
            # Flush UPDATE first so the partial unique index (WHERE ended_at IS NULL)
            # never sees two open rows transiently before the INSERT below.
            session.flush()

        session.add(
            StatusHistory(
                agent_id=agent.id,
                status=new_status,
                started_at=now,
                ended_at=None,
            )
        )
        agent.status = new_status

        if new_status == "fault":
            if count_error:
                agent.error_count += 1
            clean_reason = reason.strip() if reason and reason.strip() else "agent reported an error"
            created_alert = Alert(
                agent_id=agent.id,
                message=f"{agent.name} FAULT: {clean_reason}",
                created_at=now,
                acknowledged=False,
            )
            session.add(created_alert)

    session.commit()
    session.refresh(agent)
    if created_alert is not None:
        session.refresh(created_alert)

    if not changed:
        return False

    logger.info(
        "Agent '%s' (id=%s) status changed: %s -> %s (reason=%s)",
        agent.name,
        agent.id,
        old_status,
        new_status,
        reason.strip() if reason and reason.strip() else "-",
    )

    if created_alert is not None:
        try:
            await asyncio.to_thread(notifier.send_telegram_alert, created_alert.message)
        except Exception as exc:
            logger.warning(
                "Telegram alert failed for agent '%s' (id=%s): %s",
                agent.name,
                agent.id,
                exc,
            )

    await ws.broadcast(
        {
            "type": "status",
            "agent_id": agent.id,
            "agent": agent.name,
            "old_status": old_status,
            "status": new_status,
        }
    )

    if created_alert is not None:
        await ws.broadcast(
            {
                "type": "alert",
                "id": created_alert.id,
                "agent_id": agent.id,
                "agent": agent.name,
                "message": created_alert.message,
                "created_at": serialize_utc(created_alert.created_at),
            }
        )

    return True


async def handle_heartbeat(
    session: Session,
    payload: HeartbeatRequest,
) -> Optional[dict[str, Any]]:
    """Process an incoming agent heartbeat and return response payload, or None if unknown."""
    agent = session.exec(
        select(Agent).where(Agent.name == payload.name).with_for_update()
    ).first()
    if agent is None:
        return None

    if is_stop_ignored(agent.id):
        session.rollback()
        return {"ok": True, "status": "ignored"}

    now = utc_now()
    agent.cpu = payload.cpu
    agent.memory = payload.memory
    agent.last_heartbeat = now

    target_status = "active" if payload.status == "ok" else "fault"
    reason = None
    if target_status == "fault":
        reason = (
            payload.error.strip()
            if payload.error and payload.error.strip()
            else "agent reported an error"
        )

    await set_status(
        session,
        agent,
        target_status,
        reason=reason,
        count_error=(payload.status == "error"),
        _already_locked=True,
        _now=now,
    )

    await ws.broadcast(
        {
            "type": "metrics",
            "agent_id": agent.id,
            "agent": agent.name,
            "cpu": agent.cpu,
            "memory": agent.memory,
            "error_count": agent.error_count,
            "last_heartbeat": serialize_utc(agent.last_heartbeat),
        }
    )

    return {"status": agent.status}


async def checker_loop() -> None:
    """Periodically check active agents every 5 seconds and mark timed-out agents as fault."""
    raise NotImplementedError("Background timeout checker is implemented in Phase 3.")


def start_checker() -> None:
    """Start the background asyncio task that monitors heartbeat timeouts."""
    raise NotImplementedError("Background timeout checker is implemented in Phase 3.")


async def stop_checker() -> None:
    """Cancel and await the background timeout checker task during shutdown."""
    raise NotImplementedError("Background timeout checker is implemented in Phase 3.")
