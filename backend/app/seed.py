"""Reusable idempotent seeding logic for the default Agentra agents."""

from typing import Optional
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app import database
from app.config import SEED_AGENTS
from app.models import Agent, StatusHistory, utc_now


def seed_initial_agents(target_engine: Optional[Engine] = None) -> int:
    """Seed the 3 default agents and one open inactive history row each if empty.

    Returns the number of agents created (0 if agents already exist).
    """
    eng = target_engine or database.engine
    with Session(eng) as session:
        existing = session.exec(select(Agent)).first()
        if existing is not None:
            return 0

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
        return len(SEED_AGENTS)
