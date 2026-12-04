"""FastAPI application entrypoint, CORS, lifespan seeding, and router wiring."""

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app import config, database, process_manager, status, ws
from app.config import ALLOWED_ORIGINS
from app.routers import agents, alerts, control, heartbeat, history
from app.seed import seed_initial_agents

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize DB, reset stale statuses, start checker, and clean up on shutdown."""
    database.create_db_and_tables()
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


app = FastAPI(title="Agentra API", version="0.1.0", lifespan=lifespan)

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


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    """Basic health check endpoint for frontend and smoke testing."""
    return {"status": "ok", "service": "agentra"}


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
