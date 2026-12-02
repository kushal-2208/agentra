"""SQLite database engine and short-lived session helpers."""

from collections.abc import Generator
from sqlmodel import Session, SQLModel, create_engine

from app.config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
)


def create_db_and_tables() -> None:
    """Create all SQLModel tables if they do not exist yet."""
    SQLModel.metadata.create_all(engine)


def get_session() -> Generator[Session, None, None]:
    """Yield a short-lived SQLModel Session per request."""
    with Session(engine) as session:
        yield session
