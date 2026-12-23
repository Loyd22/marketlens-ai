import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.core.database import read_only_snapshot


def test_snapshot_uses_repeatable_read(test_engine):
    """Sinisiguro na REPEATABLE READ ang transaction isolation."""

    factory = sessionmaker(bind=test_engine)

    with read_only_snapshot(factory) as session:
        isolation_level = session.scalar(text("SHOW transaction_isolation"))

        assert isolation_level == "repeatable read"


def test_snapshot_is_read_only(test_engine):
    """Sinisiguro na read-only ang analysis transaction."""

    factory = sessionmaker(bind=test_engine)

    with read_only_snapshot(factory) as session:
        read_only = session.scalar(text("SHOW transaction_read_only"))

        assert read_only == "on"


def test_snapshot_allows_read_queries(test_engine):
    """Sinisiguro na allowed ang normal database read operations."""

    factory = sessionmaker(bind=test_engine)

    with read_only_snapshot(factory) as session:
        result = session.scalar(text("SELECT 1"))

        assert result == 1


def test_snapshot_rejects_write_queries(test_engine):
    """Sinisiguro na hindi allowed ang write sa read-only transaction."""

    factory = sessionmaker(bind=test_engine)

    with pytest.raises(DBAPIError) as error:
        with read_only_snapshot(factory) as session:
            # Walang actual rows na mabubura kahit mali ang configuration.
            session.execute(text("DELETE FROM market_candles WHERE FALSE"))

    # PostgreSQL read-only transaction violation.
    assert getattr(error.value.orig, "sqlstate", None) == "25006"


def test_snapshot_releases_transaction(test_engine):
    """Sinisiguro na tapos na ang transaction pagkatapos gamitin."""

    factory = sessionmaker(bind=test_engine)

    with read_only_snapshot(factory) as session:
        session.execute(text("SELECT 1"))

        assert session.in_transaction()

    assert not session.in_transaction()


def test_snapshot_rolls_back_on_exception(test_engine):
    """Sinisiguro na released ang transaction kapag may exception."""

    factory = sessionmaker(bind=test_engine)

    with pytest.raises(RuntimeError, match="Simulated failure"):
        with read_only_snapshot(factory) as session:
            session.execute(text("SELECT 1"))

            raise RuntimeError("Simulated failure")

    assert not session.in_transaction()

    # Sinisiguro na magagamit pa rin ang session factory.
    with read_only_snapshot(factory) as next_session:
        assert next_session.scalar(text("SELECT 1")) == 1


def test_snapshot_does_not_change_normal_session_policy(test_engine):
    """Sinisiguro na hindi naaapektuhan ang ibang database sessions."""

    factory = sessionmaker(bind=test_engine)

    with read_only_snapshot(factory) as session:
        assert session.scalar(text("SHOW transaction_read_only")) == "on"

    # Dapat bumalik sa normal transaction policy ang bagong session.
    with factory() as normal_session:
        assert normal_session.scalar(text("SHOW transaction_read_only")) == "off"
