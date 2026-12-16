"""Database engine / session (PRD V1.1 section 6.1).

SQLAlchemy 2.x + Alembic. The configured URL is MySQL in production
and Docker Compose; tests override ``get_db`` with SQLite (see
tests/test_day3_tasks.py). There is deliberately no silent fallback
to another database: if the configured URL is unreachable the
endpoints fail loudly instead of writing tasks somewhere the
operator did not choose.
"""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine():
    settings = get_settings()
    url = settings.database_url
    connect_args = (
        {"check_same_thread": False} if url.startswith("sqlite") else {}
    )
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


@lru_cache
def get_session_factory() -> sessionmaker:
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False)


# Backwards-friendly alias used by the Celery worker.
SessionLocal = get_session_factory()


def get_db():
    """FastAPI dependency: one session per request."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
