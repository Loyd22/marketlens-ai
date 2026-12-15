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


# ============================================================
# Import lifecycle timestamp verification
# ============================================================


def test_pending_import_has_initial_timestamps(
    db_session,
    series_id,
):
    """Verify the lifecycle timestamps of a newly registered import."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    db_session.refresh(record)

    assert record.status == "pending"
    assert record.updated_at is not None

    assert record.started_at is None
    assert record.finished_at is None
    assert record.heartbeat_at is None


def test_running_import_records_start_time(
    db_session,
    series_id,
):
    """Verify timestamps when an import begins execution."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    db_session.refresh(record)

    assert record.status == "running"
    assert record.started_at is not None
    assert record.heartbeat_at == record.started_at
    assert record.updated_at == record.started_at
    assert record.finished_at is None


def test_completed_import_records_finish_time(
    db_session,
    series_id,
):
    """Verify terminal timestamps after successful completion."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    started_at = record.started_at

    repository.mark_completed(record)

    db_session.refresh(record)

    assert record.status == "completed"
    assert record.started_at == started_at
    assert record.finished_at is not None
    assert record.finished_at >= started_at
    assert record.updated_at == record.finished_at
    assert record.heartbeat_at == record.finished_at
    assert record.error_message is None


def test_failed_running_import_records_finish_time(
    db_session,
    series_id,
):
    """Verify terminal timestamps after a running import fails."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    started_at = record.started_at

    repository.mark_failed(
        record,
        error_message="  Provider unavailable  ",
    )

    db_session.refresh(record)

    assert record.status == "failed"
    assert record.started_at == started_at
    assert record.finished_at is not None
    assert record.finished_at >= started_at
    assert record.heartbeat_at == record.finished_at
    assert record.updated_at == record.finished_at
    assert record.error_message == "Provider unavailable"


def test_pending_import_can_fail_without_start_time(
    db_session,
    series_id,
):
    """Preserve a missing start timestamp for pre-execution failures."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_failed(
        record,
        error_message="Initialization failed",
    )

    db_session.refresh(record)

    assert record.status == "failed"
    assert record.started_at is None
    assert record.finished_at is not None
    assert record.updated_at == record.finished_at
    assert record.heartbeat_at == record.finished_at


def test_partial_import_records_finish_time(
    db_session,
    series_id,
):
    """Verify terminal timestamps for partial import executions."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    started_at = record.started_at

    repository.mark_partial(
        record,
        reason="Provider returned no candles",
    )

    db_session.refresh(record)

    assert record.status == "partial"
    assert record.started_at == started_at
    assert record.finished_at is not None
    assert record.finished_at >= started_at
    assert record.updated_at == record.finished_at
    assert record.heartbeat_at == record.finished_at
    assert record.error_message == "Provider returned no candles"


def test_checkpoint_updates_activity_timestamps(
    db_session,
    series_id,
):
    """Verify that recording progress updates import activity."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    started_at = record.started_at

    checkpoint = record.requested_start

    repository.record_checkpoint(
        record,
        last_committed_open_time=checkpoint,
    )

    db_session.refresh(record)

    assert record.started_at == started_at
    assert record.finished_at is None
    assert record.last_committed_open_time == checkpoint
    assert record.updated_at == record.heartbeat_at
    assert record.updated_at >= started_at


def test_get_by_id_for_update_returns_import(
    db_session,
    series_id,
):
    """Verify the locking lookup retrieves the intended import."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    locked_record = repository.get_by_id_for_update(record.id)

    assert locked_record is not None
    assert locked_record.id == record.id


def test_get_by_id_for_update_returns_none_for_missing_import(
    db_session,
):
    """Return None when the requested import does not exist."""

    repository = MarketDataImportRepository(db_session)

    assert repository.get_by_id_for_update(-1) is None


@pytest.mark.parametrize(
    "terminal_status",
    ["completed", "partial", "failed"],
)
def test_terminal_import_rejects_lifecycle_changes(
    db_session,
    series_id,
    terminal_status,
):
    """Prevent ordinary lifecycle operations on terminal imports."""

    repository = MarketDataImportRepository(db_session)
    record = create_import(repository, series_id)

    repository.mark_running(record)

    # Establish the desired terminal state.
    if terminal_status == "completed":
        repository.mark_completed(record)

    elif terminal_status == "partial":
        repository.mark_partial(
            record,
            reason="Incomplete provider response",
        )

    else:
        repository.mark_failed(
            record,
            error_message="Provider unavailable",
        )

    finished_at = record.finished_at
    error_message = record.error_message

    # Reject all ordinary lifecycle transitions.
    with pytest.raises(ValueError):
        repository.mark_running(record)

    with pytest.raises(ValueError):
        repository.mark_completed(record)

    with pytest.raises(ValueError):
        repository.mark_failed(
            record,
            error_message="Unexpected failure",
        )

    with pytest.raises(ValueError):
        repository.mark_partial(
            record,
            reason="Unexpected partial result",
        )

    with pytest.raises(ValueError):
        repository.record_checkpoint(
            record,
            last_committed_open_time=record.requested_start,
        )

    db_session.refresh(record)

    # Verify the original terminal state remains unchanged.
    assert record.status == terminal_status
    assert record.finished_at == finished_at
    assert record.error_message == error_message
    assert record.last_committed_open_time is None
