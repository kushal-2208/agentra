"""FastAPI application entrypoint, CORS, lifespan seeding, and router wiring."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session, select

from app import database, process_manager
from app.config import ALLOWED_ORIGINS, SEED_AGENTS
from app.models import Agent, StatusHistory, utc_now
from app.routers import agents, alerts, control, heartbeat, history


def seed_initial_agents() -> None:
    """Seed the 3 default agents and initial inactive history rows if empty."""
    with Session(database.engine) as session:
        existing = session.exec(select(Agent)).first()
        if existing is not None:
            return

        now = utc_now()
        for item in SEED_AGENTS:
            agent = Agent(
                name=item["name"],
                description=item["description"],
                status="inactive",
            )
            session.add(agent)
            session.flush()

            initial_history = StatusHistory(
                agent_id=agent.id,
                status="inactive",
                started_at=now,
                ended_at=None,
            )
            session.add(initial_history)

        session.commit()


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
