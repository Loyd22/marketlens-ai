from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()

    database_url = URL.create(
        drivername="postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=settings.postgres_db,
    )

    return create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )


def check_database() -> None:
    """Verify PostgreSQL connectivity without exposing credentials."""
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from exc


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Create a reusable SQLAlchemy session factory."""
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        expire_on_commit=False,
    )


def get_db_session() -> Iterator[Session]:
    """Provide a session and close it after use."""
    session = get_session_factory()()

    try:
        yield session
    finally:
        session.close()


@contextmanager
def read_only_snapshot(
    session_factory: sessionmaker[Session],
) -> Iterator[Session]:
    """Gumagawa ng consistent at read-only PostgreSQL snapshot."""

    # Gumagawa ng dedicated database session para sa analysis.
    with session_factory() as session:
        with session.begin():
            # Itinatakda ang transaction policy bago mag-query.
            session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )

            # Ibinibigay ang session sa caller habang active ang snapshot.
            yield session
