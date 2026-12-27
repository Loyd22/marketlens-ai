"""Integration tests para sa economic database schema."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import insert, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base

ECONOMIC_TABLES = {
    "economic_sources",
    "economic_events",
    "economic_event_versions",
    "economic_observations",
    "economic_observation_versions",
    "economic_news_articles",
    "economic_refresh_operations",
    "economic_refresh_units",
    "economic_import_attempts",
}


def _insert_record(
    session: Session,
    table_name: str,
    **values: object,
) -> int:
    """Nag-iinsert ng test record at ibinabalik ang ID."""

    table = Base.metadata.tables[table_name]

    statement = insert(table).values(**values).returning(table.c.id)

    return session.execute(statement).scalar_one()


@pytest.fixture
def economic_records(
    db_session: Session,
) -> dict[str, int]:
    """Gumagawa ng isolated economic records para sa tests."""

    now = datetime.now(timezone.utc)
    token = uuid4()

    source_id = _insert_record(
        db_session,
        "economic_sources",
        code=f"test_{uuid4().hex}",
        name="Test Economic Provider",
        is_active=True,
    )

    event_id = _insert_record(
        db_session,
        "economic_events",
        event_key=f"test-fed-{uuid4().hex}",
        event_type="fed_rate_decision",
        country="US",
    )

    operation_id = _insert_record(
        db_session,
        "economic_refresh_operations",
        status="running",
        requested_start=now - timedelta(days=1),
        requested_end=now,
        worker_id="test_worker",
        lease_token=token,
        lease_expires_at=now + timedelta(minutes=5),
        started_at=now,
    )

    unit_id = _insert_record(
        db_session,
        "economic_refresh_units",
        operation_id=operation_id,
        source_id=source_id,
        capability="observations",
        requested_start=now - timedelta(days=1),
        requested_end=now,
        status="running",
    )

    attempt_id = _insert_record(
        db_session,
        "economic_import_attempts",
        unit_id=unit_id,
        attempt_number=1,
        execution_token=token,
    )

    observation_id = _insert_record(
        db_session,
        "economic_observations",
        event_id=event_id,
        source_id=source_id,
        indicator="fed_rate_lower",
        value_type="actual",
        reference_period=None,
    )

    return {
        "source_id": source_id,
        "event_id": event_id,
        "operation_id": operation_id,
        "unit_id": unit_id,
        "attempt_id": attempt_id,
        "observation_id": observation_id,
    }


def test_economic_tables_exist(
    db_session: Session,
) -> None:
    """Tinitiyak na existing ang lahat ng economic tables."""

    inspector = inspect(db_session.connection())

    actual_tables = set(inspector.get_table_names())

    assert ECONOMIC_TABLES.issubset(actual_tables)


def test_economic_migration_revision(
    db_session: Session,
) -> None:
    """Tinitiyak na applied ang economic migration."""

    revision = db_session.scalar(text("SELECT version_num FROM alembic_version"))

    assert revision == "4c44f9b46ce8"


def test_invalid_monthly_period_is_rejected(
    db_session: Session,
) -> None:
    """Tinitiyak na required ang tamang monthly period."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_events",
            event_key=f"test-cpi-{uuid4().hex}",
            event_type="cpi_release",
            country="US",
            reference_period=date(2026, 11, 15),
        )


def test_duplicate_monthly_event_is_rejected(
    db_session: Session,
) -> None:
    """Tinitiyak na unique ang monthly event identity."""

    reference_period = date(2099, 1, 1)

    _insert_record(
        db_session,
        "economic_events",
        event_key=f"test-cpi-{uuid4().hex}",
        event_type="cpi_release",
        country="US",
        reference_period=reference_period,
    )

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_events",
            event_key=f"test-cpi-{uuid4().hex}",
            event_type="cpi_release",
            country="US",
            reference_period=reference_period,
        )


def test_duplicate_null_reference_period_is_rejected(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak ang NULLS NOT DISTINCT uniqueness rule."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_observations",
            event_id=economic_records["event_id"],
            source_id=economic_records["source_id"],
            indicator="fed_rate_lower",
            value_type="actual",
            reference_period=None,
        )


def test_second_active_refresh_is_rejected(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na isang active refresh operation lamang."""

    now = datetime.now(timezone.utc)

    assert economic_records["operation_id"] > 0

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_refresh_operations",
            requested_start=now - timedelta(days=1),
            requested_end=now,
            status="pending",
        )


def test_running_operation_requires_ownership(
    db_session: Session,
) -> None:
    """Tinitiyak na required ang valid worker ownership."""

    now = datetime.now(timezone.utc)

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_refresh_operations",
            requested_start=now - timedelta(days=1),
            requested_end=now,
            status="running",
            started_at=now,
        )


def test_duplicate_import_attempt_is_rejected(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na unique ang attempt number sa bawat unit."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_import_attempts",
            unit_id=economic_records["unit_id"],
            attempt_number=1,
            execution_token=uuid4(),
            status="completed",
            completed_at=datetime.now(timezone.utc),
        )


def test_valid_observation_version(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na napepersist ang valid economic value."""

    version_id = _insert_record(
        db_session,
        "economic_observation_versions",
        observation_id=economic_records["observation_id"],
        import_attempt_id=economic_records["attempt_id"],
        version_key="version_1",
        value=Decimal("4.25"),
        publisher="Test Publisher",
        retrieved_at=datetime.now(timezone.utc),
        content_hash="a" * 64,
    )

    assert version_id > 0


def test_nonfinite_economic_value_is_rejected(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na rejected ang NaN financial value."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_observation_versions",
            observation_id=economic_records["observation_id"],
            import_attempt_id=economic_records["attempt_id"],
            version_key="invalid_value",
            value=Decimal("NaN"),
            publisher="Test Publisher",
            retrieved_at=datetime.now(timezone.utc),
            content_hash="b" * 64,
        )


def test_invalid_timestamp_precision_is_rejected(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na consistent ang timestamp precision."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_observation_versions",
            observation_id=economic_records["observation_id"],
            import_attempt_id=economic_records["attempt_id"],
            version_key="invalid_timestamp",
            value=Decimal("4.25"),
            publisher="Test Publisher",
            retrieved_at=datetime.now(timezone.utc),
            published_date=date(2026, 12, 10),
            published_precision="unknown",
            content_hash="c" * 64,
        )


def test_source_foreign_key_is_enforced(
    db_session: Session,
    economic_records: dict[str, int],
) -> None:
    """Tinitiyak na valid ang foreign key ng source."""

    with pytest.raises(IntegrityError), db_session.begin_nested():
        _insert_record(
            db_session,
            "economic_observations",
            event_id=economic_records["event_id"],
            source_id=-1,
            indicator="fed_rate_upper",
            value_type="actual",
            reference_period=None,
        )
