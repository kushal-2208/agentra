"""FastAPI application entrypoint, CORS, lifespan seeding, and router wiring."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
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


app = AgentraAPI(title="Agentra API", version="0.1.0", lifespan=lifespan)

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


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    """Basic health check endpoint for frontend and smoke testing."""
    return {"status": "ok", "service": "agentra"}


@app.get("/health/ready", tags=["health"])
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
