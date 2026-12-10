"""SQLModel database tables, Pydantic schemas, and UTC timestamp helpers."""

import math
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field as PydanticField, field_validator
from sqlalchemy import Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime for PostgreSQL storage."""
    return datetime.now(timezone.utc)


def serialize_utc(dt: Optional[datetime]) -> Optional[str]:
    """Serialize a UTC datetime as an ISO-8601 string ending in 'Z'."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    else:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


class Agent(SQLModel, table=True):
    """Registered AI agent monitored by Agentra."""

    __tablename__ = "agent"
    __table_args__ = (UniqueConstraint("name", name="uq_agent_name"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    description: str
    status: str = Field(default="inactive")
    cpu: float = Field(default=0.0)
    memory: float = Field(default=0.0)
    error_count: int = Field(default=0)
    last_heartbeat: Optional[datetime] = Field(default=None)


class StatusHistory(SQLModel, table=True):
    """Time interval representing a contiguous status period for an agent."""

    __tablename__ = "statushistory"
    __table_args__ = (
        Index(
            "uq_statushistory_one_open_per_agent",
            "agent_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    agent_id: int = Field(foreign_key="agent.id", index=True)
    status: str
    started_at: datetime = Field(default_factory=utc_now)
    ended_at: Optional[datetime] = Field(default=None)


class Alert(SQLModel, table=True):
    """Fault alert generated when an agent transitions into the fault state."""

    __tablename__ = "alert"

    id: Optional[int] = Field(default=None, primary_key=True)
    agent_id: int = Field(foreign_key="agent.id", index=True)
    message: str
    created_at: datetime = Field(default_factory=utc_now)
    acknowledged: bool = Field(default=False)


class HeartbeatRequest(BaseModel):
    """Incoming heartbeat payload sent every 5 seconds by agents/agent.py."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Support Bot",
                "status": "ok",
                "cpu": 14.2,
                "memory": 42.1,
                "error": None,
            }
        }
    )

    name: str = PydanticField(..., min_length=1)
    status: Literal["ok", "error"]
    cpu: float = PydanticField(..., ge=0.0, le=100.0)
    memory: float = PydanticField(..., ge=0.0, le=100.0)
    error: Optional[str] = PydanticField(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def name_must_not_be_blank(cls, value: str) -> str:
        """Reject empty or whitespace-only agent names."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned

    @field_validator("cpu", "memory")
    @classmethod
    def metric_must_be_finite(cls, value: float) -> float:
        """Reject NaN or infinite CPU/memory values."""
        if not math.isfinite(value):
            raise ValueError("metric value must be finite")
        return value


class AgentRead(BaseModel):
    """Serialized agent response with UTC 'Z' timestamps."""

    id: int
    name: str
    description: str
    status: str
    cpu: float
    memory: float
    error_count: int
    last_heartbeat: Optional[str]
    status_since: Optional[str]


class AgentControlResponse(BaseModel):
    """Response returned by POST /agents/{id}/start, /stop, and /restart."""

    id: int
    name: str
    status: str


class AlertRead(BaseModel):
    """Serialized alert response with UTC 'Z' timestamp."""

    id: int
    agent_id: int
    agent: str
    message: str
    created_at: str
    acknowledged: bool


class AlertAckResponse(BaseModel):
    """Response returned by POST /alerts/{id}/ack."""

    ok: bool = True
    alert: AlertRead


class AlertAckAllResponse(BaseModel):
    """Response returned by POST /alerts/ack-all."""

    ok: bool = True
    acknowledged: int


class HistoryRowRead(BaseModel):
    """Serialized status history interval."""

    id: int
    status: str
    started_at: str
    ended_at: Optional[str]


class HistoryResponse(BaseModel):
    """Per-agent status history rows, aggregated seconds, and uptime percentage."""

    rows: list[HistoryRowRead]
    seconds_by_status: dict[str, float]
    uptime_percent: float


class ErrorResponse(BaseModel):
    """Standard JSON error payload returned on 4xx/5xx responses."""

    detail: str


class HealthResponse(BaseModel):
    """Liveness check response."""

    status: str = "ok"
    service: str = "agentra"


class ReadinessResponse(BaseModel):
    """Database readiness check response."""

    status: str
    database: str
