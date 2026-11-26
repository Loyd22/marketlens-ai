from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.repositories.instrument_repository import InstrumentRepository
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.repositories.market_data_source_repository import (
    MarketDataSourceRepository,
)


@pytest.fixture
def series_id(db_session):
    suffix = uuid4().hex[:8]

    instrument = InstrumentRepository(db_session).add(
        symbol=f"TST/{suffix}",
        base_currency="TST",
        quote_currency="USD",
        display_name="Test Instrument",
    )

    source = MarketDataSourceRepository(db_session).add(
        code=f"import_{suffix}",
        name="Test Import Provider",
    )

    series = MarketDataSeriesRepository(db_session).add(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    return series.id


def create_import(repository, series_id):
    start = datetime(2026, 11, 10, 9, tzinfo=timezone.utc)

    return repository.create(
        series_id=series_id,
        timeframe="H1",
        requested_start=start,
        requested_end=start + timedelta(hours=3),
    )


def test_create_and_retrieve_import(db_session, series_id):
    repository = MarketDataImportRepository(db_session)

    record = create_import(repository, series_id)

    found = repository.get_by_id(record.id)

    assert found is not None
    assert found.id == record.id
    assert found.status == "pending"


def test_import_can_start_and_complete(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    assert record.status == "running"
    assert record.heartbeat_at is not None

    repository.mark_completed(record)

    assert record.status == "completed"


def test_import_failure_records_reason(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)
    repository.mark_failed(
        record,
        error_message="Provider request timed out",
    )

    assert record.status == "failed"
    assert record.error_message == "Provider request timed out"


def test_completed_import_cannot_restart(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)
    repository.mark_completed(record)

    with pytest.raises(ValueError):
        repository.mark_running(record)


def test_invalid_import_time_range(db_session, series_id):
    repository = MarketDataImportRepository(db_session)

    start = datetime(2026, 11, 10, 9, tzinfo=timezone.utc)

    with pytest.raises(ValueError):
        repository.create(
            series_id=series_id,
            timeframe="H1",
            requested_start=start,
            requested_end=start,
        )


def test_checkpoint_records_progress(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)
    repository.mark_running(record)

    checkpoint = record.requested_start + timedelta(hours=1)

    repository.record_checkpoint(
        record,
        last_committed_open_time=checkpoint,
    )

    assert record.last_committed_open_time == checkpoint
    assert record.heartbeat_at is not None


def test_checkpoint_cannot_move_backward(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)
    repository.mark_running(record)

    checkpoint = record.requested_start + timedelta(hours=2)

    repository.record_checkpoint(
        record,
        last_committed_open_time=checkpoint,
    )

    with pytest.raises(ValueError):
        repository.record_checkpoint(
            record,
            last_committed_open_time=record.requested_start,
        )

    assert record.last_committed_open_time == checkpoint


def test_checkpoint_must_be_within_range(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)
    repository.mark_running(record)

    with pytest.raises(ValueError):
        repository.record_checkpoint(
            record,
            last_committed_open_time=record.requested_end,
        )

    assert record.last_committed_open_time is None


def test_running_import_can_be_marked_partial(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)
    repository.mark_running(record)

    repository.mark_partial(
        record,
        reason="Provider returned incomplete candle coverage",
    )

    assert record.status == "partial"
    assert record.error_message == "Provider returned incomplete candle coverage"


def test_checkpoint_rollback_preserves_previous_progress(db_session, series_id):
    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)
    repository.mark_running(record)

    first_checkpoint = record.requested_start

    repository.record_checkpoint(
        record,
        last_committed_open_time=first_checkpoint,
    )

    with pytest.raises(RuntimeError):
        with db_session.begin_nested():
            repository.record_checkpoint(
                record,
                last_committed_open_time=(record.requested_start + timedelta(hours=1)),
            )
            raise RuntimeError("Simulated import failure")

    db_session.refresh(record)

    assert record.last_committed_open_time == first_checkpoint
