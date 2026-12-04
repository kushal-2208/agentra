"""FastAPI application entrypoint, CORS, lifespan seeding, and router wiring."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import (
    DisconnectionError,
    InterfaceError,
    OperationalError,
    TimeoutError as SQLAlchemyTimeoutError,
)

from app import config, database, process_manager, status, ws
from app.config import ALLOWED_ORIGINS
from app.logging_config import setup_logging
from app.models import ErrorResponse, HealthResponse, ReadinessResponse
from app.routers import agents, alerts, control, heartbeat, history
from app.seed import seed_initial_agents

setup_logging()
logger = logging.getLogger(__name__)


class StartupValidationError(RuntimeError):
    """Raised when startup settings validation or database verification fails."""


class AgentraAPI(FastAPI):
    """FastAPI application that emits concise single-line ASGI startup failures."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "lifespan":
            await super().__call__(scope, receive, send)
            return

        async def clean_send(message: dict[str, Any]) -> None:
            startup_err = getattr(self.state, "_startup_error", None)
            if message.get("type") == "lifespan.startup.failed" and startup_err:
                await send({"type": "lifespan.startup.failed", "message": startup_err})
                return
            await send(message)

        await super().__call__(scope, receive, clean_send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Validate config, check DB, reset stale statuses, start checker, and clean up."""
    setup_logging()
    app.state._startup_error = None
    try:
        config.validate_settings()
        database.create_db_and_tables(print_error=False)
    except (config.SettingsError, RuntimeError) as exc:
        msg = str(exc)
        app.state._startup_error = msg
        raise StartupValidationError(msg) from None

    seed_initial_agents()
    await status.reset_agents_on_startup()
    if config.CHECKER_ENABLED:
        status.start_checker()
    try:
        yield
    finally:
        await ws.manager.close_all(code=1001)
        await status.stop_checker()
        process_manager.stop_all()


_API_DESCRIPTION = (
    "Backend API for monitoring AI agents, collecting heartbeats, tracking status "
    "history, and managing fault alerts.\n\n"
    "### WebSocket Live Stream (`/ws`)\n"
    "OpenAPI cannot display WebSocket routes interactively. Connect to "
    "`ws://127.0.0.1:8000/ws` from an allowed origin (`http://localhost:5173` or "
    "`http://127.0.0.1:5173`) to receive real-time `status`, `alert`, and `metrics` "
    "JSON events (send `\"ping\"` for `{\"type\": \"pong\"}`). See `docs/CONTRACT.md` "
    "Section 6 for the full WebSocket protocol."
)

_OPENAPI_TAGS = [
    {"name": "health", "description": "Liveness and PostgreSQL readiness checks."},
    {"name": "agents", "description": "Agent state queries and heartbeat ingestion."},
    {"name": "alerts", "description": "Fault alert querying and acknowledgement."},
    {
        "name": "control",
        "description": "Agent subprocess Start/Stop/Restart controls (Implemented by Member 2).",
    },
    {
        "name": "history",
        "description": "Per-agent status history and uptime metrics (Implemented by Member 2).",
    },
]

app = AgentraAPI(
    title="Agentra API",
    version="0.1.0",
    description=_API_DESCRIPTION,
    openapi_tags=_OPENAPI_TAGS,
    lifespan=lifespan,
)

_STUB_OPERATION_DOCS: dict[tuple[str, str], tuple[str, str]] = {
    (
        "/agents/{id}/start",
        "post",
    ): (
        "Start agent subprocess",
        "Start the agent subprocess for `{id}` and return updated status. Implemented by Member 2.",
    ),
    (
        "/agents/{id}/stop",
        "post",
    ): (
        "Stop agent subprocess",
        "Stop the running agent subprocess for `{id}`. Implemented by Member 2.",
    ),
    (
        "/agents/{id}/restart",
        "post",
    ): (
        "Restart agent subprocess",
        "Restart the agent subprocess for `{id}`. Implemented by Member 2.",
    ),
    (
        "/agents/{id}/history",
        "get",
    ): (
        "Get agent status history",
        "Return status history rows, seconds per status, and uptime %. Implemented by Member 2.",
    ),
}


def _custom_openapi() -> dict[str, Any]:
    """Attach Member 2 stub documentation and common error responses to OpenAPI schema."""
    if app.openapi_schema is not None:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        tags=_OPENAPI_TAGS,
        routes=app.routes,
    )
    paths = schema.get("paths", {})
    for (path, method), (summary, desc) in _STUB_OPERATION_DOCS.items():
        op = paths.get(path, {}).get(method)
        if not isinstance(op, dict):
            continue
        op["summary"] = summary
        op["description"] = desc
        responses = op.setdefault("responses", {})
        responses.setdefault("200", {"description": "Operation completed successfully."})
        responses.setdefault(
            "404",
            {
                "description": "Agent not found.",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                    }
                },
            },
        )
        responses.setdefault(
            "501",
            {
                "description": "Stub endpoint not implemented yet (Implemented by Member 2).",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                    }
                },
            },
        )
        responses.setdefault(
            "503",
            {
                "description": "Database unavailable.",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                    }
                },
            },
        )

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _custom_openapi  # type: ignore[method-assign]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(heartbeat.router)
app.include_router(agents.router)
app.include_router(alerts.router)
app.include_router(control.router)
app.include_router(history.router)

_DB_CONNECTION_ERRORS = (
    OperationalError,
    InterfaceError,
    DisconnectionError,
    SQLAlchemyTimeoutError,
)


async def _database_unavailable_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Return 503 Retry-After when PostgreSQL connectivity fails."""
    logger.warning(
        "Database unavailable during %s %s (%s)",
        request.method,
        request.url.path,
        type(exc).__name__,
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable"},
        headers={"Retry-After": "5"},
    )


for _db_exc in _DB_CONNECTION_ERRORS:
    app.add_exception_handler(_db_exc, _database_unavailable_handler)


async def _unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Log unhandled traceback through redacting logger and return generic 500 JSON."""
    logger.exception(
        "Unhandled server error processing %s %s",
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


app.add_exception_handler(Exception, _unhandled_exception_handler)


def _check_database_ready() -> None:
    """Execute SELECT 1 on the active engine to verify database readiness."""
    eng = database.engine
    if eng is None:
        raise RuntimeError("Database engine is not initialized")
    with eng.connect() as conn:
        conn.execute(text("SELECT 1"))


@app.get(
    "/health",
    tags=["health"],
    response_model=HealthResponse,
    summary="Liveness check",
    description="Return static service liveness status without hitting the database.",
    responses={
        200: {"description": "Backend process is alive."},
    },
)
def health_check() -> dict[str, str]:
    """Basic health check endpoint for frontend and smoke testing."""
    return {"status": "ok", "service": "agentra"}


@app.get(
    "/health/ready",
    tags=["health"],
    response_model=ReadinessResponse,
    summary="Readiness check",
    description="Execute SELECT 1 against PostgreSQL with a short timeout and return readiness.",
    responses={
        200: {"description": "Backend and PostgreSQL are ready."},
        503: {
            "description": "Database is unreachable or timed out.",
            "model": ReadinessResponse,
        },
    },
)
async def readiness_check() -> Response:
    """Verify PostgreSQL connectivity and report service readiness."""
    try:
        await asyncio.wait_for(asyncio.to_thread(_check_database_ready), timeout=5.0)
        return JSONResponse(
            status_code=200,
            content={"status": "ready", "database": "ok"},
        )
    except Exception as exc:
        logger.warning(
            "Readiness check failed: database unavailable (%s)",
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Serve live dashboard updates over WebSocket with Origin validation."""
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        logger.warning("Rejected WebSocket connection from disallowed origin")
        await websocket.close(code=1008)
        return

    await ws.manager.connect(websocket)
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("text") == "ping":
                await ws.manager.send_json(websocket, {"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        ws.manager.disconnect(websocket)
