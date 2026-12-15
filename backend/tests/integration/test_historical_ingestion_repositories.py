from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationProgress,
    HistoricalOperationStatus,
    HistoricalProcessingStatistics,
    HistoricalWindowPlan,
    HistoricalWindowStatus,
)
from app.market_data.ingestion_contracts import IngestionFailureCode
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.instrument import Instrument
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalIngestionProgressRepository,
)
from app.repositories.historical_ingestion_window_repository import (
    HistoricalIngestionWindowRepository,
)
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)


@pytest.fixture
def repository_case(db_session: Session) -> SimpleNamespace:
    """Create isolated repositories, financial identity and a window plan."""

    suffix = uuid4().hex[:10]

    instrument = Instrument(
        symbol=f"T/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Repository Test Instrument",
    )

    source = MarketDataSource(
        code=f"repository_{suffix}",
        name="Repository Test Source",
    )

    db_session.add_all([instrument, source])
    db_session.flush()

    series = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    db_session.add(series)
    db_session.flush()

    start = datetime(2026, 11, 16, tzinfo=timezone.utc)

    market_request = MarketDataRequest(
        instrument=instrument.symbol,
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=start,
        end_time=start + timedelta(days=2),
    )

    request = HistoricalIngestionRequest(
        market_request=market_request,
        window_days=1,
    )

    plans = [
        HistoricalWindowPlan(
            window_number=number + 1,
            market_request=replace(
                market_request,
                start_time=start + timedelta(days=number),
                end_time=start + timedelta(days=number + 1),
            ),
        )
        for number in range(2)
    ]

    operation_repository = HistoricalIngestionOperationRepository(db_session)

    window_repository = HistoricalIngestionWindowRepository(db_session)

    import_repository = MarketDataImportRepository(
        db_session,
    )

    return SimpleNamespace(
        session=db_session,
        series_id=series.id,
        request=request,
        plans=plans,
        operation_repository=operation_repository,
        window_repository=window_repository,
        import_repository=import_repository,
        execution_token=uuid4(),
    )


def _register_operation(
    case: SimpleNamespace,
) -> tuple:
    """Register an operation and its complete historical plan."""

    operation = case.operation_repository.create(
        series_id=case.series_id,
        request=case.request,
    )

    windows = case.window_repository.register_plan(
        operation=operation,
        plans=case.plans,
    )

    return operation, windows


def _start_operation(
    case: SimpleNamespace,
) -> tuple:
    """Register and acquire ownership of a historical operation."""

    operation, windows = _register_operation(case)

    case.operation_repository.mark_running(
        operation,
        execution_token=case.execution_token,
    )

    return operation, windows


def _start_attempt(
    case: SimpleNamespace,
    operation_id: int,
    window_id: int,
):
    """Start a window and register its individual import attempt."""

    case.window_repository.mark_running(
        operation_id=operation_id,
        window_id=window_id,
        execution_token=case.execution_token,
    )

    record = case.import_repository.create_for_window(
        operation_id=operation_id,
        window_id=window_id,
        execution_token=case.execution_token,
    )

    case.import_repository.mark_running(record)

    return record


def test_repository_registers_complete_historical_plan(
    repository_case: SimpleNamespace,
) -> None:
    """Persist an operation with its complete ordered window plan."""

    case = repository_case

    operation, windows = _register_operation(case)

    assert operation.status == "pending"
    assert operation.window_days == 1
    assert len(windows) == 2

    stored = case.window_repository.list_for_operation(operation.id)

    assert [window.window_number for window in stored] == [1, 2]

    assert stored[0].requested_start == (case.request.market_request.start_time)

    assert stored[0].requested_end == stored[1].requested_start

    assert stored[1].requested_end == (case.request.market_request.end_time)


def test_repository_rejects_incomplete_plan_atomically(
    repository_case: SimpleNamespace,
) -> None:
    """Rollback operation registration when its plan is incomplete."""

    case = repository_case

    with pytest.raises(ValueError, match="operation end"):
        with case.session.begin_nested():
            operation = case.operation_repository.create(
                series_id=case.series_id,
                request=case.request,
            )

            case.window_repository.register_plan(
                operation=operation,
                plans=case.plans[:1],
            )

    operation_id = case.session.scalar(
        select(HistoricalIngestionOperation.id).where(
            HistoricalIngestionOperation.series_id == case.series_id
        )
    )

    assert operation_id is None


def test_repository_rejects_duplicate_plan(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent modification of an already registered historical plan."""

    case = repository_case

    operation, _ = _register_operation(case)

    with pytest.raises(ValueError, match="already exists"):
        case.window_repository.register_plan(
            operation=operation,
            plans=case.plans,
        )


def test_repository_rejects_start_without_plan(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent starting an operation without registered windows."""

    case = repository_case

    operation = case.operation_repository.create(
        series_id=case.series_id,
        request=case.request,
    )

    with pytest.raises(ValueError, match="no registered plan"):
        case.operation_repository.mark_running(
            operation,
            execution_token=case.execution_token,
        )


def test_repository_acquires_and_renews_ownership(
    repository_case: SimpleNamespace,
) -> None:
    """Persist and renew an authorized operation lease."""

    case = repository_case

    operation, _ = _start_operation(case)

    assert operation.status == "running"
    assert operation.execution_token == case.execution_token
    assert operation.started_at is not None
    assert operation.heartbeat_at is not None

    previous_expiry = operation.lease_expires_at

    case.operation_repository.renew_lease(
        operation_id=operation.id,
        execution_token=case.execution_token,
        lease_seconds=240,
    )

    assert operation.lease_expires_at > previous_expiry


def test_repository_rejects_incorrect_execution_token(
    repository_case: SimpleNamespace,
) -> None:
    """Reject window execution by an unauthorized owner."""

    case = repository_case

    operation, windows = _start_operation(case)

    with pytest.raises(ValueError, match="ownership has changed"):
        case.window_repository.mark_running(
            operation_id=operation.id,
            window_id=windows[0].id,
            execution_token=uuid4(),
        )

    assert windows[0].status == "pending"


def test_repository_rejects_expired_execution_lease(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent an expired owner from authorizing new work."""

    case = repository_case

    operation, _ = _start_operation(case)

    # Simulate lease expiration without introducing a real sleep.
    operation.lease_expires_at = operation.heartbeat_at - timedelta(seconds=1)

    case.session.flush()

    with pytest.raises(ValueError, match="lease has expired"):
        case.operation_repository.require_owned_operation(
            operation_id=operation.id,
            execution_token=case.execution_token,
        )


def test_repository_rejects_out_of_order_window(
    repository_case: SimpleNamespace,
) -> None:
    """Require sequential historical window execution."""

    case = repository_case

    operation, windows = _start_operation(case)

    with pytest.raises(ValueError, match="execute in sequence"):
        case.window_repository.mark_running(
            operation_id=operation.id,
            window_id=windows[1].id,
            execution_token=case.execution_token,
        )


def test_repository_preserves_start_time_after_resume(
    repository_case: SimpleNamespace,
) -> None:
    """Resume a paused operation using a new execution token."""

    case = repository_case

    operation, _ = _start_operation(case)

    original_start = operation.started_at

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.PAUSED,
        reason="Execution paused safely",
    )

    assert operation.execution_token is None
    assert operation.lease_expires_at is None
    assert operation.finished_at is None

    new_token = uuid4()

    case.operation_repository.mark_running(
        operation,
        execution_token=new_token,
    )

    assert operation.started_at == original_start
    assert operation.execution_token == new_token

    with pytest.raises(ValueError, match="ownership has changed"):
        case.operation_repository.require_owned_operation(
            operation_id=operation.id,
            execution_token=case.execution_token,
        )


def test_repository_registers_linked_import_attempt(
    repository_case: SimpleNamespace,
) -> None:
    """Derive import identity from its operation and historical window."""

    case = repository_case

    operation, windows = _start_operation(case)

    record = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    assert record.series_id == operation.series_id
    assert record.timeframe == operation.timeframe
    assert record.window_id == windows[0].id
    assert record.attempt_number == 1
    assert record.execution_token == case.execution_token
    assert record.requested_start == windows[0].requested_start
    assert record.requested_end == windows[0].requested_end
    assert record.status == "running"


def test_repository_rejects_second_active_attempt(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent concurrent unfinished attempts for one window."""

    case = repository_case

    operation, windows = _start_operation(case)

    _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    with pytest.raises(ValueError, match="already has an active attempt"):
        case.import_repository.create_for_window(
            operation_id=operation.id,
            window_id=windows[0].id,
            execution_token=case.execution_token,
        )


def test_repository_rejects_stopping_with_active_import(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent releasing ownership with an unfinished import."""

    case = repository_case

    operation, windows = _start_operation(case)

    _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    with pytest.raises(ValueError, match="unresolved active import"):
        case.operation_repository.stop(
            operation_id=operation.id,
            execution_token=case.execution_token,
            status=HistoricalOperationStatus.PAUSED,
            reason="Stop requested",
        )


def test_repository_requires_durable_window_outcome(
    repository_case: SimpleNamespace,
) -> None:
    """Reject window completion before its import has completed."""

    case = repository_case

    operation, windows = _start_operation(case)

    _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    with pytest.raises(ValueError, match="durable import outcome"):
        case.window_repository.finalize(
            operation_id=operation.id,
            window_id=windows[0].id,
            execution_token=case.execution_token,
            status=HistoricalWindowStatus.COMPLETED,
        )


def test_repository_persists_retry_schedule(
    repository_case: SimpleNamespace,
) -> None:
    """Persist failed attempt classification and future retry eligibility."""

    case = repository_case

    operation, windows = _start_operation(case)

    record = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    case.import_repository.mark_failed(
        record,
        error_message="Provider request timed out",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    retry_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    window = case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.RETRY_WAIT,
        reason="Provider request timed out",
        next_retry_at=retry_at,
    )

    assert record.failure_code == "provider_timeout"
    assert window.status == "retry_wait"
    assert window.next_retry_at == retry_at

    with pytest.raises(ValueError, match="not yet eligible"):
        case.window_repository.mark_running(
            operation_id=operation.id,
            window_id=window.id,
            execution_token=case.execution_token,
        )


def test_repository_preserves_attempt_history_after_retry(
    repository_case: SimpleNamespace,
) -> None:
    """Create a second attempt without replacing the first failed attempt."""

    case = repository_case

    operation, windows = _start_operation(case)

    first = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    case.import_repository.mark_failed(
        first,
        error_message="Provider timeout",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    window = case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.RETRY_WAIT,
        reason="Provider timeout",
        next_retry_at=(datetime.now(timezone.utc) + timedelta(minutes=5)),
    )

    # Simulate an elapsed retry schedule without sleeping.
    window.next_retry_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    case.session.flush()

    second = _start_attempt(
        case,
        operation.id,
        window.id,
    )

    history = case.import_repository.list_for_window(window.id)

    assert [record.attempt_number for record in history] == [1, 2]
    assert history[0].status == "failed"
    assert history[1].status == "running"
    assert first.id != second.id


def test_repository_finalizes_fatal_operation_failure(
    repository_case: SimpleNamespace,
) -> None:
    """Persist a fatal failure while retaining pending historical windows."""

    case = repository_case

    operation, windows = _start_operation(case)

    record = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    case.import_repository.mark_failed(
        record,
        error_message="Historical correction required",
        failure_code=IngestionFailureCode.CORRECTION_REQUIRED,
    )

    case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.FAILED,
        reason="Historical correction required",
    )

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.FAILED,
        reason="Historical correction required",
    )

    assert operation.status == "failed"
    assert operation.execution_token is None
    assert operation.finished_at is not None

    stored = case.window_repository.list_for_operation(operation.id)

    assert [window.status for window in stored] == [
        "failed",
        "pending",
    ]

    with pytest.raises(ValueError, match="pending or paused"):
        case.operation_repository.mark_running(
            operation,
            execution_token=uuid4(),
        )


def test_progress_repository_returns_none_for_missing_operation(
    db_session: Session,
) -> None:
    """Return no snapshot or result for an unknown operation."""

    repository = HistoricalIngestionProgressRepository(db_session)

    missing_id = 9_223_372_036_854_775_807

    assert repository.get_snapshot(missing_id) is None
    assert repository.get_result(missing_id) is None


def test_progress_repository_reports_pending_operation(
    repository_case: SimpleNamespace,
) -> None:
    """Report registered windows before any ingestion attempts."""

    case = repository_case

    operation, _ = _register_operation(case)

    repository = HistoricalIngestionProgressRepository(case.session)

    snapshot = repository.get_snapshot(operation.id)

    assert snapshot is not None
    assert snapshot.operation_id == operation.id
    assert snapshot.series_id == case.series_id
    assert snapshot.status == HistoricalOperationStatus.PENDING

    assert snapshot.progress == HistoricalOperationProgress(
        total_windows=2,
        pending_windows=2,
    )

    assert snapshot.statistics == HistoricalProcessingStatistics()

    assert snapshot.progress.progress_percentage == 0
    assert snapshot.progress.success_percentage == 0
    assert snapshot.error_message is None


def test_progress_repository_rejects_pending_operation_result(
    repository_case: SimpleNamespace,
) -> None:
    """Reject a stopped-operation result for pending execution."""

    case = repository_case

    operation, _ = _register_operation(case)

    repository = HistoricalIngestionProgressRepository(case.session)

    with pytest.raises(ValueError, match="stopped execution"):
        repository.get_result(operation.id)


def test_progress_repository_reports_running_window(
    repository_case: SimpleNamespace,
) -> None:
    """Report active execution without marking it as terminal."""

    case = repository_case

    operation, windows = _start_operation(case)

    _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    snapshot = repository.get_snapshot(operation.id)

    assert snapshot is not None
    assert snapshot.status == HistoricalOperationStatus.RUNNING

    assert snapshot.progress == HistoricalOperationProgress(
        total_windows=2,
        pending_windows=1,
        running_windows=1,
    )

    assert snapshot.progress.progress_percentage == 0
    assert snapshot.progress.remaining_windows == 2
    assert snapshot.statistics.received_count == 0


def test_progress_repository_rejects_running_operation_result(
    repository_case: SimpleNamespace,
) -> None:
    """Prevent active execution from being returned as a final result."""

    case = repository_case

    operation, _ = _start_operation(case)

    repository = HistoricalIngestionProgressRepository(case.session)

    with pytest.raises(ValueError, match="stopped execution"):
        repository.get_result(operation.id)


def test_progress_repository_aggregates_multiple_attempts(
    repository_case: SimpleNamespace,
) -> None:
    """Count each window once while summing every durable attempt."""

    case = repository_case

    operation, windows = _start_operation(case)

    first = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    # Simulate a failed batch with one detected invalid candle.
    first.received_count = 10
    first.invalid_count = 1

    case.session.flush()

    case.import_repository.mark_failed(
        first,
        error_message="Simulated failed batch",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    window = case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.RETRY_WAIT,
        reason="Simulated retry",
        next_retry_at=(datetime.now(timezone.utc) + timedelta(minutes=5)),
    )

    # Simulate an eligible retry without waiting.
    window.next_retry_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    case.session.flush()

    second = _start_attempt(
        case,
        operation.id,
        window.id,
    )

    # Simulate successfully committed candle-processing counters.
    second.received_count = 24
    second.inserted_count = 20
    second.duplicate_count = 3
    second.correction_count = 1

    case.session.flush()

    case.import_repository.mark_completed(second)

    case.window_repository.finalize(
        operation_id=operation.id,
        window_id=window.id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.COMPLETED,
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    snapshot = repository.get_snapshot(operation.id)

    assert snapshot is not None

    assert snapshot.progress == HistoricalOperationProgress(
        total_windows=2,
        pending_windows=1,
        completed_windows=1,
    )

    assert snapshot.statistics == HistoricalProcessingStatistics(
        received_count=34,
        inserted_count=20,
        duplicate_count=3,
        invalid_count=1,
        correction_count=1,
    )

    assert snapshot.statistics.processed_count == 24
    assert snapshot.statistics.unprocessed_count == 9

    assert snapshot.progress.progress_percentage == 50
    assert snapshot.progress.success_percentage == 50


def test_progress_repository_excludes_standalone_imports(
    repository_case: SimpleNamespace,
) -> None:
    """Exclude standalone imports from historical operation statistics."""

    case = repository_case

    operation, _ = _register_operation(case)

    market_request = case.request.market_request

    standalone = case.import_repository.create(
        series_id=case.series_id,
        timeframe=market_request.timeframe.value,
        requested_start=market_request.start_time,
        requested_end=market_request.end_time,
    )

    case.import_repository.mark_running(standalone)

    standalone.received_count = 100
    standalone.inserted_count = 100

    case.session.flush()

    case.import_repository.mark_completed(standalone)

    repository = HistoricalIngestionProgressRepository(case.session)

    snapshot = repository.get_snapshot(operation.id)

    assert snapshot is not None
    assert snapshot.statistics == HistoricalProcessingStatistics()


def test_progress_repository_isolates_operations(
    repository_case: SimpleNamespace,
) -> None:
    """Exclude attempts belonging to another historical operation."""

    case = repository_case

    first_operation, _ = _register_operation(case)

    second_operation, windows = _start_operation(case)

    record = _start_attempt(
        case,
        second_operation.id,
        windows[0].id,
    )

    record.received_count = 24
    record.inserted_count = 24

    case.session.flush()

    case.import_repository.mark_completed(record)

    case.window_repository.finalize(
        operation_id=second_operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.COMPLETED,
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    first = repository.get_snapshot(first_operation.id)
    second = repository.get_snapshot(second_operation.id)

    assert first is not None
    assert second is not None

    assert first.statistics.received_count == 0
    assert first.progress.completed_windows == 0

    assert second.statistics.received_count == 24
    assert second.progress.completed_windows == 1


def test_progress_repository_returns_paused_result(
    repository_case: SimpleNamespace,
) -> None:
    """Build a validated resumable result from persisted state."""

    case = repository_case

    operation, _ = _start_operation(case)

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.PAUSED,
        reason="Execution paused safely",
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    result = repository.get_result(operation.id)

    assert result is not None
    assert result.status == HistoricalOperationStatus.PAUSED
    assert result.can_resume is True
    assert result.is_terminal is False
    assert result.error_message == "Execution paused safely"
    assert result.progress.remaining_windows == 2


def test_progress_repository_returns_completed_result(
    repository_case: SimpleNamespace,
) -> None:
    """Build a successful result after every window completes."""

    case = repository_case

    operation, windows = _start_operation(case)

    for window in windows:
        record = _start_attempt(
            case,
            operation.id,
            window.id,
        )

        # Simulate one committed batch for each window.
        record.received_count = 24
        record.inserted_count = 24

        case.session.flush()

        case.import_repository.mark_completed(record)

        case.window_repository.finalize(
            operation_id=operation.id,
            window_id=window.id,
            execution_token=case.execution_token,
            status=HistoricalWindowStatus.COMPLETED,
        )

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.COMPLETED,
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    result = repository.get_result(operation.id)

    assert result is not None
    assert result.status == HistoricalOperationStatus.COMPLETED
    assert result.is_successful is True
    assert result.is_terminal is True
    assert result.can_resume is False

    assert result.progress.progress_percentage == 100
    assert result.progress.success_percentage == 100
    assert result.statistics.received_count == 48
    assert result.statistics.inserted_count == 48
    assert result.error_message is None


def test_progress_repository_returns_partial_result(
    repository_case: SimpleNamespace,
) -> None:
    """Distinguish fully processed operations from successful operations."""

    case = repository_case

    operation, windows = _start_operation(case)

    first = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    first.received_count = 24
    first.inserted_count = 24

    case.session.flush()

    case.import_repository.mark_completed(first)

    case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.COMPLETED,
    )

    second = _start_attempt(
        case,
        operation.id,
        windows[1].id,
    )

    case.import_repository.mark_partial(
        second,
        reason="Provider returned no candles",
    )

    case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[1].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.PARTIAL,
        reason="Provider returned no candles",
    )

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.PARTIAL,
        reason="One window returned no candles",
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    result = repository.get_result(operation.id)

    assert result is not None
    assert result.status == HistoricalOperationStatus.PARTIAL
    assert result.is_terminal is True
    assert result.is_successful is False
    assert result.progress.progress_percentage == 100
    assert result.progress.success_percentage == 50
    assert result.statistics.inserted_count == 24


def test_progress_repository_returns_failed_result(
    repository_case: SimpleNamespace,
) -> None:
    """Report fatal execution failure with remaining pending windows."""

    case = repository_case

    operation, windows = _start_operation(case)

    record = _start_attempt(
        case,
        operation.id,
        windows[0].id,
    )

    case.import_repository.mark_failed(
        record,
        error_message="Correction authorization required",
        failure_code=IngestionFailureCode.CORRECTION_REQUIRED,
    )

    case.window_repository.finalize(
        operation_id=operation.id,
        window_id=windows[0].id,
        execution_token=case.execution_token,
        status=HistoricalWindowStatus.FAILED,
        reason="Correction authorization required",
    )

    case.operation_repository.stop(
        operation_id=operation.id,
        execution_token=case.execution_token,
        status=HistoricalOperationStatus.FAILED,
        reason="Correction authorization required",
    )

    repository = HistoricalIngestionProgressRepository(case.session)

    result = repository.get_result(operation.id)

    assert result is not None
    assert result.status == HistoricalOperationStatus.FAILED
    assert result.is_terminal is True
    assert result.can_resume is False
    assert result.progress.failed_windows == 1
    assert result.progress.pending_windows == 1
    assert result.progress.progress_percentage == 50
    assert result.progress.success_percentage == 0
