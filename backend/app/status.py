"""Status transition logic, stop cooldown tracking, startup reset, and background checker (Member 1)."""

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app import config, database, notifier, ws
from app.models import Agent, Alert, HeartbeatRequest, StatusHistory, serialize_utc, utc_now

logger = logging.getLogger("agentra.status")

VALID_STATUSES = {"active", "fault", "inactive"}

_stop_lock = threading.Lock()
_stopped_at: dict[int, float] = {}
_checker_task: Optional[asyncio.Task] = None


def _ensure_utc(dt: datetime) -> datetime:
    """Return a timezone-aware UTC datetime."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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
    _broadcast: bool = True,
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

    now = _ensure_utc(_now) if _now is not None else utc_now()
    old_status = agent.status
    changed = old_status != new_status
    created_alert: Optional[Alert] = None
    new_history: Optional[StatusHistory] = None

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

        new_history = StatusHistory(
            agent_id=agent.id,
            status=new_status,
            started_at=now,
            ended_at=None,
        )
        session.add(new_history)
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
    if new_history is not None:
        session.refresh(new_history)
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

    if _broadcast:
        status_since = serialize_utc(new_history.started_at if new_history is not None else now)
        await ws.broadcast(
            {
                "type": "status",
                "agent_id": agent.id,
                "agent": agent.name,
                "old_status": old_status,
                "status": new_status,
                "status_since": status_since,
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
                    "acknowledged": created_alert.acknowledged,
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


def _is_agent_stale(session: Session, agent: Agent, now: datetime) -> bool:
    """Return True if an active agent's last sign of life is older than HEARTBEAT_TIMEOUT."""
    if agent.status != "active":
        return False

    last_seen = agent.last_heartbeat
    if last_seen is None:
        open_history = session.exec(
            select(StatusHistory).where(
                StatusHistory.agent_id == agent.id,
                StatusHistory.ended_at.is_(None),
            )
        ).first()
        if open_history is None:
            return False
        last_seen = open_history.started_at

    age_seconds = (_ensure_utc(now) - _ensure_utc(last_seen)).total_seconds()
    return age_seconds > config.HEARTBEAT_TIMEOUT


async def mark_if_stale(agent_id: int, now: Optional[datetime] = None) -> bool:
    """Lock an agent row, verify it is still active and stale, and mark it fault if so."""
    check_now = _ensure_utc(now) if now is not None else utc_now()
    with Session(database.engine) as session:
        agent = session.exec(
            select(Agent).where(Agent.id == agent_id).with_for_update()
        ).first()
        if agent is None or agent.status != "active":
            session.rollback()
            return False

        if not _is_agent_stale(session, agent, check_now):
            session.rollback()
            return False

        return await set_status(
            session,
            agent,
            "fault",
            reason="heartbeat lost",
            count_error=False,
            _already_locked=True,
            _now=check_now,
        )


async def check_once(now: Optional[datetime] = None) -> list[str]:
    """Run one stale-heartbeat check across active agents and return changed agent names."""
    check_now = _ensure_utc(now) if now is not None else utc_now()
    with Session(database.engine) as session:
        active_agents = session.exec(
            select(Agent).where(Agent.status == "active").order_by(Agent.id)
        ).all()
        candidates = [
            (agent.id, agent.name)
            for agent in active_agents
            if agent.id is not None and _is_agent_stale(session, agent, check_now)
        ]

    changed_agents: list[str] = []
    for agent_id, agent_name in candidates:
        try:
            if await mark_if_stale(agent_id, now=check_now):
                changed_agents.append(agent_name)
        except Exception as exc:
            logger.warning(
                "Heartbeat check failed for agent '%s' (id=%s): %s",
                agent_name,
                agent_id,
                exc,
            )
    return changed_agents


async def reset_agents_on_startup() -> int:
    """Reset any non-inactive agents to inactive on backend startup without creating alerts."""
    with _stop_lock:
        _stopped_at.clear()

    with Session(database.engine) as session:
        target_ids = [
            agent_id
            for agent_id in session.exec(
                select(Agent.id).where(Agent.status != "inactive").order_by(Agent.id)
            ).all()
            if agent_id is not None
        ]

    reset_count = 0
    for agent_id in target_ids:
        with Session(database.engine) as session:
            agent = session.exec(
                select(Agent).where(Agent.id == agent_id).with_for_update()
            ).first()
            if agent is not None and agent.status != "inactive":
                changed = await set_status(
                    session,
                    agent,
                    "inactive",
                    reason="backend restarted",
                    count_error=False,
                    _already_locked=True,
                    _broadcast=False,
                )
                if changed:
                    reset_count += 1
    return reset_count


async def checker_loop() -> None:
    """Periodically check active agents every CHECK_INTERVAL seconds."""
    logger.info(
        "Heartbeat checker started (interval=%ss, timeout=%ss)",
        config.CHECK_INTERVAL,
        config.HEARTBEAT_TIMEOUT,
    )
    try:
        while True:
            try:
                await check_once()
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError) as exc:
                logger.warning(
                    "Heartbeat checker tick failed: %s",
                    database.format_db_connection_error(
                        database.engine.url.render_as_string(hide_password=True),
                        exc,
                    ),
                )
            except Exception as exc:
                logger.warning("Heartbeat checker tick failed: %s", exc)
            await asyncio.sleep(config.CHECK_INTERVAL)
    except asyncio.CancelledError:
        logger.info("Heartbeat checker stopped")
        raise


def start_checker() -> asyncio.Task:
    """Start the background asyncio task that monitors heartbeat timeouts."""
    global _checker_task
    if _checker_task is not None and not _checker_task.done():
        return _checker_task
    _checker_task = asyncio.create_task(
        checker_loop(), name="agentra-heartbeat-checker"
    )
    return _checker_task


async def stop_checker() -> None:
    """Cancel and await the background timeout checker task during shutdown."""
    global _checker_task
    task = _checker_task
    _checker_task = None
    if task is None:
        return
    if not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
