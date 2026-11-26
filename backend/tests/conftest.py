from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.orm import Session

from app.core.config import get_settings

TEST_DATABASE = "marketlens_test"


@pytest.fixture(scope="session")
def test_engine() -> Iterator[Engine]:
    """Create an engine exclusively for the integration test DB."""
    settings = get_settings()

    if settings.postgres_db == TEST_DATABASE:
        raise RuntimeError(
            "Do not use the integration test database "
            "as the normal application database."
        )

    url = URL.create(
        drivername="postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=TEST_DATABASE,
    )

    engine = create_engine(url, pool_pre_ping=True)

    try:
        with engine.connect() as connection:
            actual = connection.scalar(text("SELECT current_database()"))

            if actual != TEST_DATABASE:
                raise RuntimeError("Refusing to use a non-test database")

        yield engine

    finally:
        engine.dispose()


@pytest.fixture
def db_connection(
    test_engine: Engine,
) -> Iterator[Connection]:
    """Run each database test inside a rollback-only transaction."""
    with test_engine.connect() as connection:
        transaction = connection.begin()

        try:
            actual = connection.scalar(text("SELECT current_database()"))

            if actual != TEST_DATABASE:
                raise RuntimeError("Unsafe integration test database")

            yield connection

        finally:
            transaction.rollback()


@pytest.fixture
def db_session(
    db_connection: Connection,
) -> Iterator[Session]:
    """Provide a SQLAlchemy session bound to the test transaction."""
    with Session(
        bind=db_connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as session:
        yield session
