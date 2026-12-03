"""FastAPI application entrypoint, CORS, lifespan seeding, and router wiring."""

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import database, process_manager
from app.config import ALLOWED_ORIGINS
from app.routers import agents, alerts, control, heartbeat, history
from app.seed import seed_initial_agents

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database tables and seed agents on startup; stop subprocesses on shutdown."""
    database.create_db_and_tables()
    seed_initial_agents()
    try:
        yield
    finally:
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
