from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    HistoricalDownloaderBusyError,
    HistoricalExecutionCoordinationError,
    HistoricalExecutionOwnershipError,
    ImportLifecycleError,
    InactiveMarketDataIdentityError,
    InstrumentNotFoundError,
    MarketDataSeriesNotFoundError,
    MarketDataSourceNotFoundError,
    NonRetryableProviderError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    UnsupportedProviderRequestError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationResult,
    HistoricalOperationStatus,
    HistoricalWindowStatus,
)
from app.market_data.historical_recovery_contracts import (
    HistoricalRecoveryResult,
)
from app.market_data.historical_retry_policy import (
    HistoricalRetryAction,
)
from app.market_data.ingestion_contracts import IngestionResult
from app.market_data.provider import MarketDataProvider
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.instrument import Instrument
from app.models.market_candle import MarketCandle
from app.models.market_candle_revision import MarketCandleRevision
from app.models.market_data_import import MarketDataImport
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.repositories.historical_ingestion_window_repository import (
    HistoricalIngestionWindowRepository,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
    HistoricalExecutionOwnership,
)
from app.services.historical_execution_supervisor import (
    HistoricalExecutionSupervisor,
)
from app.services.historical_ingestion_service import (
    HistoricalIngestionService,
)
from app.services.historical_recovery_service import (
    HistoricalRecoveryService,
)
from app.services.market_candle_write_service import (
    CandleInput,
    MarketCandleWriteService,
)
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)


@pytest.fixture
def registration_case(
    test_engine: Engine,
) -> Iterator[SimpleNamespace]:
    """Create isolated committed identities for registration tests."""

    suffix = uuid4().hex[:10]

    factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    with factory.begin() as session:
        instrument = Instrument(
            symbol=f"T/{suffix}",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Historical Registration Test",
        )

        source = MarketDataSource(
            code=f"registration_{suffix}",
            name="Registration Test Provider",
        )

        session.add_all([instrument, source])
        session.flush()

        series = MarketDataSeries(
            instrument_id=instrument.id,
            source_id=source.id,
            feed_code="default",
            quote_type="bid",
            price_unit="USD",
        )

        session.add(series)
        session.flush()

        instrument_id = instrument.id
        source_id = source.id
        series_id = series.id

        symbol = instrument.symbol
        provider_code = source.code

    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = provider_code

    start = datetime(2026, 11, 1, tzinfo=timezone.utc)

    request = HistoricalIngestionRequest(
        market_request=MarketDataRequest(
            instrument=symbol,
            feed_code="default",
            timeframe=Timeframe.H1,
            quote_type=QuoteType.BID,
            start_time=start,
            end_time=start + timedelta(days=20),
        ),
        window_days=7,
    )

    service = HistoricalIngestionService(
        session_factory=factory,
        provider=provider,
    )

    try:
        yield SimpleNamespace(
            service=service,
            request=request,
            provider=provider,
            session_factory=factory,
            instrument_id=instrument_id,
            source_id=source_id,
            series_id=series_id,
        )

    finally:
        # Remove only fixture-owned records in FK-safe order.
        with factory.begin() as session:
            # Remove revisions before their parent candles and imports.
            candle_ids = select(MarketCandle.id).where(
                MarketCandle.series_id == series_id
            )

            session.execute(
                delete(MarketCandleRevision).where(
                    MarketCandleRevision.candle_id.in_(candle_ids)
                )
            )

            session.execute(
                delete(MarketCandle).where(MarketCandle.series_id == series_id)
            )

            session.execute(
                delete(MarketDataImport).where(MarketDataImport.series_id == series_id)
            )

            # Remove historical windows before their parent operations.
            operation_ids = select(HistoricalIngestionOperation.id).where(
                HistoricalIngestionOperation.series_id == series_id
            )

            session.execute(
                delete(HistoricalIngestionWindow).where(
                    HistoricalIngestionWindow.operation_id.in_(operation_ids)
                )
            )

            session.execute(
                delete(HistoricalIngestionOperation).where(
                    HistoricalIngestionOperation.series_id == series_id
                )
            )

            session.execute(
                delete(MarketDataSeries).where(MarketDataSeries.id == series_id)
            )

            session.execute(
                delete(MarketDataSource).where(MarketDataSource.id == source_id)
            )

            session.execute(delete(Instrument).where(Instrument.id == instrument_id))


def _assert_no_registered_operations(
    case: SimpleNamespace,
) -> None:
    """Verify that failed registration left no durable operation."""

    with case.session_factory() as session:
        operation_id = session.scalar(
            select(HistoricalIngestionOperation.id)
            .where(HistoricalIngestionOperation.series_id == case.series_id)
            .limit(1)
        )

        assert operation_id is None


def test_register_operation_persists_complete_plan(
    registration_case: SimpleNamespace,
) -> None:
    """Commit the historical operation and all expected windows."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        windows = list(
            session.scalars(
                select(HistoricalIngestionWindow)
                .where(HistoricalIngestionWindow.operation_id == operation_id)
                .order_by(HistoricalIngestionWindow.window_number)
            )
        )

        assert operation is not None
        assert operation.status == "pending"
        assert operation.series_id == case.series_id
        assert operation.window_days == 7
        assert operation.execution_token is None
        assert operation.lease_expires_at is None

        assert len(windows) == 3

        assert [window.window_number for window in windows] == [1, 2, 3]

        assert [
            (window.requested_end - window.requested_start).days for window in windows
        ] == [7, 7, 6]

        assert all(window.status == "pending" for window in windows)

        assert windows[0].requested_start == case.request.market_request.start_time

        assert windows[-1].requested_end == case.request.market_request.end_time

        for previous, current in zip(windows, windows[1:]):
            assert previous.requested_end == current.requested_start


def test_registration_does_not_execute_ingestion(
    registration_case: SimpleNamespace,
) -> None:
    """Register the operation without fetching data or creating imports."""

    case = registration_case

    case.service.register_operation(case.request)

    case.provider.fetch_candles.assert_not_called()

    with case.session_factory() as session:
        import_id = session.scalar(
            select(MarketDataImport.id)
            .where(MarketDataImport.series_id == case.series_id)
            .limit(1)
        )

        assert import_id is None


def test_registration_exposes_pending_snapshot(
    registration_case: SimpleNamespace,
) -> None:
    """Expose durable progress immediately after registration."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.operation_id == operation_id
    assert snapshot.series_id == case.series_id
    assert snapshot.status == HistoricalOperationStatus.PENDING

    assert snapshot.progress.total_windows == 3
    assert snapshot.progress.pending_windows == 3
    assert snapshot.progress.progress_percentage == 0

    assert snapshot.statistics.received_count == 0
    assert snapshot.statistics.processed_count == 0


def test_registration_rolls_back_complete_plan(
    registration_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback the operation when window registration fails."""

    case = registration_case

    original_register = HistoricalIngestionWindowRepository.register_plan

    def register_then_fail(
        repository: HistoricalIngestionWindowRepository,
        **kwargs,
    ):
        """Flush actual windows and fail before transaction commit."""

        original_register(
            repository,
            **kwargs,
        )

        raise RuntimeError("Simulated plan registration failure")

    monkeypatch.setattr(
        HistoricalIngestionWindowRepository,
        "register_plan",
        register_then_fail,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated plan registration failure",
    ):
        case.service.register_operation(case.request)

    _assert_no_registered_operations(case)

    case.provider.fetch_candles.assert_not_called()


def test_registration_rejects_unknown_instrument(
    registration_case: SimpleNamespace,
) -> None:
    """Reject historical operations for unregistered instruments."""

    case = registration_case

    request = replace(
        case.request,
        market_request=replace(
            case.request.market_request,
            instrument="UNKNOWN/TEST",
        ),
    )

    with pytest.raises(InstrumentNotFoundError):
        case.service.register_operation(request)

    _assert_no_registered_operations(case)


def test_registration_rejects_unknown_provider(
    registration_case: SimpleNamespace,
) -> None:
    """Reject historical operations for unregistered providers."""

    case = registration_case

    case.provider.provider_code = f"unknown_{uuid4().hex[:10]}"

    with pytest.raises(MarketDataSourceNotFoundError):
        case.service.register_operation(case.request)

    _assert_no_registered_operations(case)


def test_registration_rejects_unknown_series(
    registration_case: SimpleNamespace,
) -> None:
    """Reject requests without a matching registered market series."""

    case = registration_case

    request = replace(
        case.request,
        market_request=replace(
            case.request.market_request,
            feed_code="unknown",
        ),
    )

    with pytest.raises(MarketDataSeriesNotFoundError):
        case.service.register_operation(request)

    _assert_no_registered_operations(case)


@pytest.mark.parametrize(
    "identity",
    ["instrument", "source"],
)
def test_registration_rejects_inactive_identity(
    registration_case: SimpleNamespace,
    identity: str,
) -> None:
    """Prevent historical registration for inactive financial identities."""

    case = registration_case

    with case.session_factory.begin() as session:
        if identity == "instrument":
            record = session.get(
                Instrument,
                case.instrument_id,
            )
        else:
            record = session.get(
                MarketDataSource,
                case.source_id,
            )

        assert record is not None
        record.is_active = False

    with pytest.raises(InactiveMarketDataIdentityError):
        case.service.register_operation(case.request)

    _assert_no_registered_operations(case)


def test_registration_allows_independent_identical_operations(
    registration_case: SimpleNamespace,
) -> None:
    """Allow separate historical runs for the same requested interval."""

    case = registration_case

    first_id = case.service.register_operation(case.request)
    second_id = case.service.register_operation(case.request)

    assert first_id != second_id

    first = case.service.get_snapshot(first_id)
    second = case.service.get_snapshot(second_id)

    assert first is not None
    assert second is not None

    assert first.progress.total_windows == 3
    assert second.progress.total_windows == 3


def test_get_snapshot_returns_none_for_missing_operation(
    registration_case: SimpleNamespace,
) -> None:
    """Return no snapshot when the requested operation does not exist."""

    result = registration_case.service.get_snapshot(9_223_372_036_854_775_807)

    assert result is None


@pytest.mark.parametrize(
    "invalid_request",
    [None, {}, "request"],
)
def test_registration_rejects_invalid_request_type(
    registration_case: SimpleNamespace,
    invalid_request: object,
) -> None:
    """Reject invalid request types before registering historical state."""

    case = registration_case

    with pytest.raises(
        TypeError,
        match="request must be a HistoricalIngestionRequest",
    ):
        case.service.register_operation(invalid_request)

    _assert_no_registered_operations(case)


@pytest.fixture
def coordinator(
    test_engine: Engine,
    registration_case: SimpleNamespace,
) -> HistoricalExecutionCoordinator:
    """Create a coordinator using the isolated test database."""

    return HistoricalExecutionCoordinator(
        engine=test_engine,
        session_factory=registration_case.session_factory,
    )


def test_coordinator_rejects_competing_downloader(
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent another database session from holding the global lock."""

    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)

        with pytest.raises(HistoricalDownloaderBusyError):
            with coordinator.acquire_global_lock():
                pytest.fail("Competing downloader acquired the lock")

        # The original executor must retain its lock.
        coordinator.verify_global_lock(connection)


def test_coordinator_releases_global_lock(
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Allow another execution after the lock context exits."""

    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)

    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)


def test_coordinator_releases_lock_after_exception(
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Release downloader exclusivity when execution raises an error."""

    with pytest.raises(
        RuntimeError,
        match="Simulated execution interruption",
    ):
        with coordinator.acquire_global_lock():
            raise RuntimeError("Simulated execution interruption")

    # A new executor must be able to acquire the released lock.
    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)


def test_coordinator_acquires_operation_ownership(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Persist a running operation and its unique execution token."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        assert ownership.operation_id == operation_id
        assert ownership.execution_token.int != 0

        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=connection,
        )

        # Verify the committed state through an independent session.
        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None
            assert operation.status == "running"
            assert operation.execution_token == (ownership.execution_token)

            assert operation.lease_expires_at is not None
            assert operation.heartbeat_at is not None
            assert operation.started_at is not None
            assert operation.lease_expires_at > operation.heartbeat_at

    case.provider.fetch_candles.assert_not_called()


def test_coordinator_renews_execution_lease(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Extend the lease without changing execution ownership."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
            lease_seconds=60,
        )

        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None

            original_expiration = operation.lease_expires_at
            original_heartbeat = operation.heartbeat_at

        coordinator.renew_lease(
            ownership=ownership,
            lock_connection=connection,
            lease_seconds=120,
        )

        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None
            assert operation.execution_token == (ownership.execution_token)

            assert operation.lease_expires_at > original_expiration

            assert operation.heartbeat_at >= original_heartbeat


def test_coordinator_rejects_invalid_ownership_token(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Prevent another execution token from renewing the operation."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        unauthorized = replace(
            ownership,
            execution_token=uuid4(),
        )

        with pytest.raises(HistoricalExecutionOwnershipError):
            coordinator.renew_lease(
                ownership=unauthorized,
                lock_connection=connection,
            )

        # The valid owner must remain authorized.
        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=connection,
        )


def test_coordinator_rejects_expired_lease(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Prevent an expired executor from restoring its previous lease."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        with case.session_factory.begin() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None

            # Expire the lease using PostgreSQL's clock.
            operation.lease_expires_at = session.scalar(
                text("SELECT clock_timestamp() - INTERVAL '1 second'")
            )

        with pytest.raises(HistoricalExecutionOwnershipError):
            coordinator.renew_lease(
                ownership=ownership,
                lock_connection=connection,
            )


def test_coordinator_detects_global_lock_loss(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Reject further coordination after advisory lock ownership is lost."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        # Release advisory locks on this dedicated test session.
        connection.execute(text("SELECT pg_advisory_unlock_all()"))

        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="lock is no longer held",
        ):
            coordinator.renew_lease(
                ownership=ownership,
                lock_connection=connection,
            )


def test_coordinator_rejects_invalidated_connection(
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent automatic reconnection from implying lock ownership."""

    with coordinator.acquire_global_lock() as connection:
        connection.invalidate()

        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="connection is unavailable",
        ):
            coordinator.verify_global_lock(connection)


def test_coordinator_rejects_running_operation_reacquisition(
    coordinator: HistoricalExecutionCoordinator,
    registration_case: SimpleNamespace,
) -> None:
    """Prevent replacement of an existing running execution token."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        with pytest.raises(HistoricalExecutionOwnershipError):
            coordinator.acquire_operation(
                operation_id=operation_id,
                lock_connection=connection,
            )

        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=connection,
        )


def _make_window_candle(
    request: MarketDataRequest,
) -> ProviderCandle:
    """Create deterministic valid candle data for a requested window."""

    return ProviderCandle(
        open_time=request.start_time,
        open=Decimal("3900.00"),
        high=Decimal("3910.00"),
        low=Decimal("3890.00"),
        close=Decimal("3905.00"),
        volume=Decimal("10.00"),
        is_complete=True,
    )


def _execute_test_operation(
    case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    operation_id: int,
) -> HistoricalOperationResult:
    """Execute a registered operation through controlled test ownership."""

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        return case.service._execute_registered_operation(
            coordinator=coordinator,
            ownership=ownership,
            lock_connection=connection,
        )


def test_historical_execution_completes_all_windows(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Execute all registered windows in chronological order."""

    case = registration_case

    # Return one valid candle for each historical window.
    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(case.request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.COMPLETED
    assert result.progress.total_windows == 3
    assert result.progress.completed_windows == 3
    assert result.statistics.inserted_count == 3
    assert result.statistics.received_count == 3
    assert result.error_message is None

    # Verify chronological execution and contiguous boundaries.
    calls = case.provider.fetch_candles.call_args_list
    assert len(calls) == 3

    requests = [call.args[0] for call in calls]

    assert requests[0].start_time == (case.request.market_request.start_time)

    assert requests[-1].end_time == (case.request.market_request.end_time)

    for previous, current in zip(requests, requests[1:]):
        assert previous.end_time == current.start_time

    # Verify actual database persistence.
    with case.session_factory() as session:
        candles = list(
            session.scalars(
                select(MarketCandle).where(MarketCandle.series_id == case.series_id)
            )
        )

        assert len(candles) == 3

        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None


def test_historical_execution_continues_after_partial_window(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Continue execution when a window returns no historical candles."""

    case = registration_case

    def fetch_window(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Return an empty response for the first window only."""

        if request.start_time == (case.request.market_request.start_time):
            return []

        return [_make_window_candle(request)]

    case.provider.fetch_candles.side_effect = fetch_window

    operation_id = case.service.register_operation(case.request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.PARTIAL
    assert result.progress.completed_windows == 2
    assert result.progress.partial_windows == 1
    assert result.progress.remaining_windows == 0
    assert result.statistics.inserted_count == 2

    assert case.provider.fetch_candles.call_count == 3


def test_historical_execution_stops_after_fatal_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Stop the operation without executing remaining pending windows."""

    case = registration_case

    case.provider.fetch_candles.side_effect = UnsupportedProviderRequestError(
        "Simulated unsupported provider request"
    )

    operation_id = case.service.register_operation(case.request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.FAILED
    assert result.progress.failed_windows == 1
    assert result.progress.pending_windows == 2
    assert result.progress.running_windows == 0
    assert result.statistics.inserted_count == 0
    assert result.error_message is not None

    case.provider.fetch_candles.assert_called_once()


def test_historical_execution_pauses_after_retry_exhaustion(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Pause remaining work when a retryable window exhausts its budget."""

    case = registration_case

    # Every provider attempt fails with the same temporary error.
    case.provider.fetch_candles.side_effect = ProviderTimeoutError(
        "Simulated provider timeout"
    )

    request = replace(
        case.request,
        max_attempts_per_window=2,
        retry_base_delay_seconds=1,
        request_delay_seconds=0,
    )

    operation_id = case.service.register_operation(request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    # The failed window is terminal, but other windows remain pending.
    assert result.status == HistoricalOperationStatus.PAUSED
    assert result.can_resume
    assert result.progress.failed_windows == 1
    assert result.progress.pending_windows == 2
    assert result.progress.running_windows == 0
    assert result.progress.retry_wait_windows == 0
    assert result.statistics.inserted_count == 0

    assert result.error_message is not None
    assert "retry budget exhausted" in result.error_message

    with case.session_factory() as session:
        attempts = list(
            session.scalars(
                select(MarketDataImport)
                .where(MarketDataImport.series_id == case.series_id)
                .order_by(MarketDataImport.attempt_number)
            )
        )

        # Preserve both failed attempts as independent audit records.
        assert len(attempts) == 2
        assert [attempt.attempt_number for attempt in attempts] == [1, 2]

        assert all(attempt.status == "failed" for attempt in attempts)

        assert all(attempt.failure_code == "provider_timeout" for attempt in attempts)

        assert attempts[0].window_id == attempts[1].window_id

        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is None

    assert case.provider.fetch_candles.call_count == 2

    # Pausing must release downloader exclusivity.
    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)


def test_worker_renews_lease_independently(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Renew a lease without sharing the main database connection."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
            lease_seconds=60,
        )

        backend_pid = coordinator.get_lock_backend_pid(connection)

        renewed = Event()

        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None
            original_expiration = operation.lease_expires_at

        def renew() -> None:
            """Execute real lease renewal from the heartbeat thread."""

            coordinator.renew_lease_from_worker(
                ownership=ownership,
                lock_backend_pid=backend_pid,
                lease_seconds=120,
            )

            renewed.set()

        supervisor = HistoricalExecutionSupervisor(
            renew_lease=renew,
            heartbeat_interval_seconds=0.01,
        )

        supervisor.start()

        try:
            assert renewed.wait(timeout=5)
            supervisor.checkpoint()

        finally:
            supervisor.stop()

        supervisor.raise_if_failed()

        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None
            assert operation.execution_token == (ownership.execution_token)

            assert operation.lease_expires_at > original_expiration


def test_worker_rejects_lost_global_lock(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent heartbeat renewal after downloader exclusivity is lost."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        backend_pid = coordinator.get_lock_backend_pid(connection)

        connection.execute(text("SELECT pg_advisory_unlock_all()"))

        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="lock is no longer held",
        ):
            coordinator.renew_lease_from_worker(
                ownership=ownership,
                lock_backend_pid=backend_pid,
            )


def test_historical_execution_applies_request_pacing(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Apply the configured delay only between provider requests."""

    case = registration_case

    request = replace(
        case.request,
        request_delay_seconds=3,
    )

    operation_id = case.service.register_operation(request)

    execution_events: list[str] = []

    def fetch(
        market_request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Record actual provider invocation order."""

        execution_events.append("fetch")

        return [_make_window_candle(market_request)]

    def record_wait(
        supervisor: HistoricalExecutionSupervisor,
        seconds: float,
    ) -> None:
        """Record pacing without unnecessarily delaying the test."""

        supervisor.checkpoint()

        execution_events.append(f"wait:{seconds}")

    case.provider.fetch_candles.side_effect = fetch

    monkeypatch.setattr(
        HistoricalExecutionSupervisor,
        "wait",
        record_wait,
    )

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.COMPLETED

    assert execution_events == [
        "fetch",
        "wait:3",
        "fetch",
        "wait:3",
        "fetch",
    ]


def test_historical_execution_rejects_data_after_lock_loss(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent candle persistence when the global lock is lost."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        def fetch_then_lose_lock(
            request: MarketDataRequest,
        ) -> list[ProviderCandle]:
            """Simulate global ownership loss during provider retrieval."""

            connection.execute(text("SELECT pg_advisory_unlock_all()"))

            return [_make_window_candle(request)]

        case.provider.fetch_candles.side_effect = fetch_then_lose_lock

        with pytest.raises(
            HistoricalExecutionCoordinationError,
        ):
            case.service._execute_registered_operation(
                coordinator=coordinator,
                ownership=ownership,
                lock_connection=connection,
            )

    with case.session_factory() as session:
        candles = list(
            session.scalars(
                select(MarketCandle).where(MarketCandle.series_id == case.series_id)
            )
        )

        assert candles == []

        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        # Preserve the running attempt for future recovery.
        assert len(attempts) == 1
        assert attempts[0].status == "running"
        assert attempts[0].inserted_count == 0

    case.provider.fetch_candles.assert_called_once()


def test_historical_execution_is_idempotent_across_operations(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reimport identical historical windows without duplicate storage."""

    case = registration_case

    request = replace(
        case.request,
        request_delay_seconds=0,
    )

    case.provider.fetch_candles.side_effect = lambda market_request: [
        _make_window_candle(market_request)
    ]

    first_id = case.service.register_operation(request)
    second_id = case.service.register_operation(request)

    first = _execute_test_operation(
        case,
        coordinator,
        first_id,
    )

    second = _execute_test_operation(
        case,
        coordinator,
        second_id,
    )

    assert first.status == HistoricalOperationStatus.COMPLETED
    assert second.status == HistoricalOperationStatus.COMPLETED

    assert first.statistics.inserted_count == 3
    assert first.statistics.duplicate_count == 0

    assert second.statistics.inserted_count == 0
    assert second.statistics.duplicate_count == 3
    assert second.statistics.correction_count == 0

    with case.session_factory() as session:
        candle_count = session.scalar(
            select(func.count(MarketCandle.id)).where(
                MarketCandle.series_id == case.series_id
            )
        )

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id))
            .join(
                MarketCandle,
                MarketCandleRevision.candle_id == MarketCandle.id,
            )
            .where(MarketCandle.series_id == case.series_id)
        )

        import_count = session.scalar(
            select(func.count(MarketDataImport.id)).where(
                MarketDataImport.series_id == case.series_id
            )
        )

        assert candle_count == 3
        assert revision_count == 3
        assert import_count == 6


def test_historical_execution_all_empty_windows_is_partial(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Classify an entirely empty historical operation as partial."""

    case = registration_case

    case.provider.fetch_candles.return_value = []

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.PARTIAL
    assert result.progress.completed_windows == 0
    assert result.progress.partial_windows == 3
    assert result.progress.failed_windows == 0
    assert result.progress.remaining_windows == 0

    assert result.statistics.received_count == 0
    assert result.statistics.processed_count == 0
    assert result.error_message is not None

    assert case.provider.fetch_candles.call_count == 3


def test_historical_execution_final_window_failure_is_partial(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Preserve successful windows when the final window fails."""

    case = registration_case

    requested_end = case.request.market_request.end_time

    def fetch_window(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Return valid data except for the final requested window."""

        if request.end_time == requested_end:
            raise UnsupportedProviderRequestError("Simulated final window failure")

        return [_make_window_candle(request)]

    case.provider.fetch_candles.side_effect = fetch_window

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status == HistoricalOperationStatus.PARTIAL
    assert result.progress.completed_windows == 2
    assert result.progress.failed_windows == 1
    assert result.progress.remaining_windows == 0

    assert result.statistics.inserted_count == 2
    assert result.error_message is not None
    assert "Simulated final window failure" in result.error_message

    assert case.provider.fetch_candles.call_count == 3


def test_historical_execution_renews_lease_during_fetch(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Maintain the historical lease while provider retrieval is active."""

    case = registration_case

    fetching = Event()
    renewed_during_fetch = Event()

    original_renew = coordinator.renew_lease_from_worker

    def tracked_renew(**kwargs) -> None:
        """Observe committed lease renewal during provider retrieval."""

        original_renew(**kwargs)

        if fetching.is_set():
            renewed_during_fetch.set()

    def fast_supervisor(
        renew_lease: Callable[[], None],
    ) -> HistoricalExecutionSupervisor:
        """Use a short heartbeat interval for deterministic testing."""

        return HistoricalExecutionSupervisor(
            renew_lease=renew_lease,
            heartbeat_interval_seconds=0.01,
        )

    def fetch_window(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Wait for independent heartbeat renewal before returning."""

        fetching.set()

        try:
            assert renewed_during_fetch.wait(timeout=5)

            return [_make_window_candle(request)]

        finally:
            fetching.clear()

    monkeypatch.setattr(
        coordinator,
        "renew_lease_from_worker",
        tracked_renew,
    )

    monkeypatch.setattr(
        "app.services.historical_ingestion_service.HistoricalExecutionSupervisor",
        fast_supervisor,
    )

    case.provider.fetch_candles.side_effect = fetch_window

    # Limit this test to one window to isolate heartbeat behavior.
    request = replace(
        case.request,
        market_request=replace(
            case.request.market_request,
            end_time=(case.request.market_request.start_time + timedelta(days=1)),
        ),
        request_delay_seconds=0,
    )

    operation_id = case.service.register_operation(request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert renewed_during_fetch.is_set()
    assert result.status == HistoricalOperationStatus.COMPLETED
    assert result.statistics.inserted_count == 1

    case.provider.fetch_candles.assert_called_once()


def test_historical_execution_rolls_back_writes_after_lock_loss(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback financial writes when downloader ownership is interrupted."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    original_write = MarketDataIngestionService._write_batch

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        def write_then_lose_lock(
            service: MarketDataIngestionService,
            session: Session,
            candles: list[CandleInput],
            *,
            import_id: int,
            accept_correction: bool,
        ) -> tuple[int, int, int]:
            """Perform real financial writes before simulating lock loss."""

            outcomes = original_write(
                service,
                session,
                candles,
                import_id=import_id,
                accept_correction=accept_correction,
            )

            # Confirm that the transaction actually wrote a candle.
            assert outcomes[0] == 1

            # Lose downloader exclusivity before transaction commit.
            connection.execute(text("SELECT pg_advisory_unlock_all()"))

            return outcomes

        monkeypatch.setattr(
            MarketDataIngestionService,
            "_write_batch",
            write_then_lose_lock,
        )

        with pytest.raises(
            HistoricalExecutionCoordinationError,
        ):
            case.service._execute_registered_operation(
                coordinator=coordinator,
                ownership=ownership,
                lock_connection=connection,
            )

    with case.session_factory() as session:
        candle_count = session.scalar(
            select(func.count(MarketCandle.id)).where(
                MarketCandle.series_id == case.series_id
            )
        )

        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        assert candle_count == 0
        assert len(attempts) == 1

        record = attempts[0]

        assert record.status == "running"
        assert record.received_count == 0
        assert record.inserted_count == 0
        assert record.last_committed_open_time is None

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.import_id == record.id
            )
        )

        assert revision_count == 0

    case.provider.fetch_candles.assert_called_once()

    # Confirm that a new downloader can acquire the released lock.
    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)


def test_historical_execution_rejects_mismatched_import_result(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reject a window outcome that differs from committed import metadata."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(ownership)

        assert request is not None
        assert request.execution_context is not None

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Execute and commit the actual import.
        result = ingestion_service.ingest(request)

        # Construct a valid result object with incorrect counters.
        mismatched_result: IngestionResult = replace(
            result,
            inserted_count=0,
            duplicate_count=1,
        )

        with pytest.raises(
            ImportLifecycleError,
            match="differs from committed database state",
        ):
            case.service._finalize_window(
                ownership=ownership,
                request=request,
                result=mismatched_result,
            )

        # Verify that rejected finalization changed no durable state.
        with case.session_factory() as session:
            window = session.get(
                HistoricalIngestionWindow,
                request.execution_context.window_id,
            )

            record = session.get(
                MarketDataImport,
                result.import_id,
            )

            assert window is not None
            assert window.status == "running"

            assert record is not None
            assert record.status == "completed"
            assert record.inserted_count == 1
            assert record.duplicate_count == 0

        # The correct durable outcome remains eligible for finalization.
        status, retry_action = case.service._finalize_window(
            ownership=ownership,
            request=request,
            result=result,
        )

        assert status.value == "completed"
        assert retry_action is None


def test_historical_execution_retries_then_continues(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Recover from a temporary provider failure and continue sequentially."""

    case = registration_case

    request = replace(
        case.request,
        max_attempts_per_window=3,
        retry_base_delay_seconds=1,
        request_delay_seconds=0,
    )

    first_window_start = request.market_request.start_time
    fetch_count = 0

    def fetch_window(
        market_request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Fail the first attempt and return valid data afterward."""

        nonlocal fetch_count

        fetch_count += 1

        if fetch_count == 1:
            raise ProviderTimeoutError("Simulated temporary provider timeout")

        return [_make_window_candle(market_request)]

    case.provider.fetch_candles.side_effect = fetch_window

    operation_id = case.service.register_operation(request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    # One failed attempt must not prevent eventual completion.
    assert result.status == HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 3
    assert result.progress.failed_windows == 0
    assert result.statistics.inserted_count == 3

    calls = case.provider.fetch_candles.call_args_list

    assert len(calls) == 4

    # The second provider request must retry the same window.
    assert calls[0].args[0].start_time == first_window_start
    assert calls[1].args[0] == calls[0].args[0]

    with case.session_factory() as session:
        windows = list(
            session.scalars(
                select(HistoricalIngestionWindow)
                .where(HistoricalIngestionWindow.operation_id == operation_id)
                .order_by(HistoricalIngestionWindow.window_number)
            )
        )

        attempts = list(
            session.scalars(
                select(MarketDataImport)
                .where(MarketDataImport.window_id == windows[0].id)
                .order_by(MarketDataImport.attempt_number)
            )
        )

        assert len(attempts) == 2

        assert attempts[0].attempt_number == 1
        assert attempts[0].status == "failed"
        assert attempts[0].failure_code == "provider_timeout"

        assert attempts[1].attempt_number == 2
        assert attempts[1].status == "completed"
        assert attempts[1].inserted_count == 1

        assert all(window.status == "completed" for window in windows)

        assert all(window.next_retry_at is None for window in windows)


def test_historical_execution_suspends_rate_limited_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent automatic retries after a provider rate-limit response."""

    case = registration_case

    case.provider.fetch_candles.side_effect = ProviderRateLimitedError(
        "Simulated HTTP 429"
    )

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    with pytest.raises(
        HistoricalExecutionCoordinationError,
        match="requires manual investigation",
    ):
        _execute_test_operation(
            case,
            coordinator,
            operation_id,
        )

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.status == HistoricalOperationStatus.RUNNING
    assert snapshot.progress.running_windows == 1
    assert snapshot.progress.pending_windows == 2

    with case.session_factory() as session:
        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert attempts[0].failure_code == "provider_rate_limited"

    # Rate limiting must not trigger another provider invocation.
    case.provider.fetch_candles.assert_called_once()


def test_historical_retry_schedule_is_persisted_and_enforced(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Persist retry scheduling and reject premature execution."""

    case = registration_case

    # Make the retry delay deterministic.
    monkeypatch.setattr(
        "app.services.historical_ingestion_service.random",
        lambda: 0.0,
    )

    case.provider.fetch_candles.side_effect = ProviderTimeoutError(
        "Simulated provider timeout"
    )

    operation_id = case.service.register_operation(
        replace(
            case.request,
            retry_base_delay_seconds=60,
            request_delay_seconds=0,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(ownership)

        assert request is not None
        assert request.execution_context is not None

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Commit the first failed import attempt.
        result = ingestion_service.ingest(request)

        status, action = case.service._finalize_window(
            ownership=ownership,
            request=request,
            result=result,
        )

        assert status is HistoricalWindowStatus.RETRY_WAIT
        assert action is HistoricalRetryAction.RETRY

        window_id = request.execution_context.window_id

        # Verify committed retry scheduling independently.
        with case.session_factory() as session:
            window = session.get(
                HistoricalIngestionWindow,
                window_id,
            )

            attempt = session.get(
                MarketDataImport,
                result.import_id,
            )

            now = session.scalar(select(func.clock_timestamp()))

            assert window is not None
            assert window.status == "retry_wait"
            assert window.next_retry_at is not None
            assert window.next_retry_at > now
            assert window.finished_at is None

            assert attempt is not None
            assert attempt.status == "failed"
            assert attempt.attempt_number == 1

            scheduled_at = window.next_retry_at

        # Reject a retry attempted before its scheduled time.
        with pytest.raises(
            ValueError,
            match="Historical retry is not yet eligible",
        ):
            with case.session_factory.begin() as session:
                repository = HistoricalIngestionWindowRepository(session)

                repository.mark_running(
                    operation_id=operation_id,
                    window_id=window_id,
                    execution_token=ownership.execution_token,
                )

        # Verify that rejection did not modify durable state.
        with case.session_factory() as session:
            window = session.get(
                HistoricalIngestionWindow,
                window_id,
            )

            attempts = list(
                session.scalars(
                    select(MarketDataImport).where(
                        MarketDataImport.window_id == window_id
                    )
                )
            )

            assert window is not None
            assert window.status == "retry_wait"
            assert window.next_retry_at == scheduled_at
            assert len(attempts) == 1

        case.provider.fetch_candles.assert_called_once()


def test_historical_execution_renews_lease_during_retry_wait(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Maintain execution ownership throughout persisted retry waiting."""

    case = registration_case

    waiting = Event()
    renewed_during_wait = Event()

    original_renew = coordinator.renew_lease_from_worker
    original_wait = HistoricalExecutionSupervisor.wait

    def tracked_renew(**kwargs) -> None:
        """Observe a committed heartbeat during retry waiting."""

        original_renew(**kwargs)

        if waiting.is_set():
            renewed_during_wait.set()

    def tracked_wait(
        supervisor: HistoricalExecutionSupervisor,
        seconds: float,
    ) -> None:
        """Verify independent renewal during a positive retry delay."""

        if seconds <= 0:
            original_wait(supervisor, seconds)
            return

        waiting.set()

        try:
            assert renewed_during_wait.wait(timeout=5)

            original_wait(supervisor, seconds)

        finally:
            waiting.clear()

    def fast_supervisor(
        renew_lease: Callable[[], None],
    ) -> HistoricalExecutionSupervisor:
        """Create a supervisor with a shorter test heartbeat interval."""

        return HistoricalExecutionSupervisor(
            renew_lease=renew_lease,
            heartbeat_interval_seconds=0.01,
        )

    monkeypatch.setattr(
        coordinator,
        "renew_lease_from_worker",
        tracked_renew,
    )

    monkeypatch.setattr(
        HistoricalExecutionSupervisor,
        "wait",
        tracked_wait,
    )

    monkeypatch.setattr(
        "app.services.historical_ingestion_service.HistoricalExecutionSupervisor",
        fast_supervisor,
    )

    request = replace(
        case.request,
        market_request=replace(
            case.request.market_request,
            end_time=(case.request.market_request.start_time + timedelta(days=1)),
        ),
        retry_base_delay_seconds=1,
        request_delay_seconds=0,
    )

    case.provider.fetch_candles.side_effect = [
        ProviderTimeoutError("Simulated temporary timeout"),
        [_make_window_candle(request.market_request)],
    ]

    operation_id = case.service.register_operation(request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert renewed_during_wait.is_set()
    assert result.status == HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 1
    assert result.statistics.inserted_count == 1

    assert case.provider.fetch_candles.call_count == 2


def test_historical_execution_stops_after_lock_loss_during_retry_wait(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent another provider attempt after retry-wait lock loss."""

    case = registration_case

    case.provider.fetch_candles.side_effect = ProviderTimeoutError(
        "Simulated provider timeout"
    )

    operation_id = case.service.register_operation(
        replace(
            case.request,
            retry_base_delay_seconds=1,
            request_delay_seconds=0,
        )
    )

    original_wait = HistoricalExecutionSupervisor.wait

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        def wait_then_lose_lock(
            supervisor: HistoricalExecutionSupervisor,
            seconds: float,
        ) -> None:
            """Release downloader exclusivity during retry waiting."""

            if seconds > 0:
                connection.execute(text("SELECT pg_advisory_unlock_all()"))

            original_wait(supervisor, seconds)

        monkeypatch.setattr(
            HistoricalExecutionSupervisor,
            "wait",
            wait_then_lose_lock,
        )

        with pytest.raises(
            HistoricalExecutionCoordinationError,
        ):
            case.service._execute_registered_operation(
                coordinator=coordinator,
                ownership=ownership,
                lock_connection=connection,
            )

    # No second provider attempt should have occurred.
    case.provider.fetch_candles.assert_called_once()

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.status == HistoricalOperationStatus.RUNNING
    assert snapshot.progress.retry_wait_windows == 1
    assert snapshot.progress.pending_windows == 2

    with case.session_factory() as session:
        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        assert len(attempts) == 1
        assert attempts[0].status == "failed"

        window = session.get(
            HistoricalIngestionWindow,
            attempts[0].window_id,
        )

        assert window is not None
        assert window.status == "retry_wait"
        assert window.next_retry_at is not None

    # Verify that downloader exclusivity can be acquired again.
    with coordinator.acquire_global_lock() as connection:
        coordinator.verify_global_lock(connection)


@pytest.mark.parametrize(
    ("successful_windows", "expected_status"),
    [
        (0, HistoricalOperationStatus.FAILED),
        (2, HistoricalOperationStatus.PARTIAL),
    ],
)
def test_historical_execution_exhausts_final_window(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    successful_windows: int,
    expected_status: HistoricalOperationStatus,
) -> None:
    """Aggregate final-window exhaustion without incorrectly pausing."""

    case = registration_case

    market_request = case.request.market_request

    if successful_windows == 0:
        # Restrict this scenario to one failing historical window.
        market_request = replace(
            market_request,
            end_time=(market_request.start_time + timedelta(days=1)),
        )

    request = replace(
        case.request,
        market_request=market_request,
        max_attempts_per_window=2,
        retry_base_delay_seconds=1,
        request_delay_seconds=0,
    )

    def fetch_window(
        current_request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Fail every attempt belonging to the final window."""

        if current_request.end_time == request.market_request.end_time:
            raise ProviderTimeoutError("Simulated final-window timeout")

        return [_make_window_candle(current_request)]

    case.provider.fetch_candles.side_effect = fetch_window

    operation_id = case.service.register_operation(request)

    result = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.status is expected_status
    assert result.is_terminal
    assert not result.can_resume

    assert result.progress.completed_windows == successful_windows
    assert result.progress.failed_windows == 1
    assert result.progress.remaining_windows == 0

    assert result.statistics.inserted_count == successful_windows

    assert result.error_message is not None
    assert "retry budget exhausted" in result.error_message

    assert case.provider.fetch_candles.call_count == successful_windows + 2

    # Verify that successful financial records remain committed.
    with case.session_factory() as session:
        candle_count = session.scalar(
            select(func.count(MarketCandle.id)).where(
                MarketCandle.series_id == case.series_id
            )
        )

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id))
            .join(
                MarketCandle,
                MarketCandleRevision.candle_id == MarketCandle.id,
            )
            .where(MarketCandle.series_id == case.series_id)
        )

        assert candle_count == successful_windows
        assert revision_count == successful_windows

        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None


def test_historical_execution_resumes_paused_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Resume pending windows without reopening terminal windows."""

    case = registration_case

    request = replace(
        case.request,
        max_attempts_per_window=1,
        request_delay_seconds=0,
    )

    failed_window_start = request.market_request.start_time + timedelta(days=7)

    def initial_fetch(
        market_request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Complete the first window and exhaust the second window."""

        if market_request.start_time == failed_window_start:
            raise ProviderTimeoutError("Simulated second-window timeout")

        return [_make_window_candle(market_request)]

    case.provider.fetch_candles.side_effect = initial_fetch

    operation_id = case.service.register_operation(request)

    paused = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert paused.status == HistoricalOperationStatus.PAUSED
    assert paused.progress.completed_windows == 1
    assert paused.progress.failed_windows == 1
    assert paused.progress.pending_windows == 1
    assert paused.statistics.inserted_count == 1

    assert case.provider.fetch_candles.call_count == 2

    with case.session_factory() as session:
        initial_attempt_ids = set(
            session.scalars(
                select(MarketDataImport.id).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        original_candle_id = session.scalar(
            select(MarketCandle.id).where(MarketCandle.series_id == case.series_id)
        )

        assert len(initial_attempt_ids) == 2
        assert original_candle_id is not None

    # Simulate the provider becoming available again.
    case.provider.fetch_candles.reset_mock()

    case.provider.fetch_candles.side_effect = lambda market_request: [
        _make_window_candle(market_request)
    ]

    resumed = _execute_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert resumed.operation_id == operation_id
    assert resumed.status == HistoricalOperationStatus.PARTIAL

    assert resumed.progress.completed_windows == 2
    assert resumed.progress.failed_windows == 1
    assert resumed.progress.remaining_windows == 0

    assert resumed.statistics.inserted_count == 2
    assert resumed.statistics.duplicate_count == 0

    # Only the remaining pending window should have been fetched.
    case.provider.fetch_candles.assert_called_once()

    resumed_request = case.provider.fetch_candles.call_args.args[0]

    assert resumed_request.start_time == (
        request.market_request.start_time + timedelta(days=14)
    )

    with case.session_factory() as session:
        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        final_attempt_ids = {attempt.id for attempt in attempts}

        assert len(attempts) == 3

        # Existing attempt records must not be replaced.
        assert initial_attempt_ids.issubset(final_attempt_ids)

        original_candle = session.get(
            MarketCandle,
            original_candle_id,
        )

        assert original_candle is not None

        candle_count = session.scalar(
            select(func.count(MarketCandle.id)).where(
                MarketCandle.series_id == case.series_id
            )
        )

        assert candle_count == 2

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id))
            .join(
                MarketCandle,
                MarketCandleRevision.candle_id == MarketCandle.id,
            )
            .where(MarketCandle.series_id == case.series_id)
        )

        assert revision_count == 2


def test_historical_execution_suspends_unclassified_provider_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Suspend provider failures outside the automatic retry allowlist."""

    case = registration_case

    case.provider.fetch_candles.side_effect = NonRetryableProviderError(
        "Simulated unclassified provider failure"
    )

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    with pytest.raises(
        HistoricalExecutionCoordinationError,
        match="requires manual investigation",
    ):
        _execute_test_operation(
            case,
            coordinator,
            operation_id,
        )

    case.provider.fetch_candles.assert_called_once()

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.status == HistoricalOperationStatus.RUNNING
    assert snapshot.progress.running_windows == 1
    assert snapshot.progress.pending_windows == 2

    with case.session_factory() as session:
        attempts = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert attempts[0].failure_code == "provider_error"
        assert attempts[0].inserted_count == 0


def test_recovery_rejects_unexpired_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent recovery from replacing a valid execution lease."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    # Establish the original execution ownership.
    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    # Global lock availability alone must not authorize recovery.
    with coordinator.acquire_global_lock() as connection:
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="lease has not expired",
        ):
            coordinator.recover_operation(
                operation_id=operation_id,
                lock_connection=connection,
            )

        # Confirm that the original ownership remains valid.
        coordinator.verify_ownership(
            ownership=original,
            lock_connection=connection,
        )

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.status == "running"
        assert operation.execution_token == original.execution_token

    case.provider.fetch_candles.assert_not_called()


def test_recovery_replaces_expired_ownership(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Replace expired ownership without restarting the operation."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    # Simulate the original executor crashing and its lease expiring.
    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        original_started_at = operation.started_at

        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    # Acquire replacement execution ownership.
    with coordinator.acquire_global_lock() as connection:
        recovered = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        assert recovered.operation_id == operation_id

        assert recovered.execution_token != original.execution_token

        coordinator.verify_ownership(
            ownership=recovered,
            lock_connection=connection,
        )

        with case.session_factory() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            now = session.scalar(select(func.clock_timestamp()))

            assert operation is not None
            assert operation.status == "running"
            assert operation.started_at == original_started_at
            assert operation.series_id == case.series_id

            assert operation.execution_token == recovered.execution_token

            assert operation.lease_expires_at is not None
            assert operation.lease_expires_at > now
            assert operation.heartbeat_at is not None

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.progress.pending_windows == 3

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rejects_stale_executor(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent the previous executor from using outdated ownership."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        # Capture a request containing the original execution token.
        stale_request = case.service._select_next_window(original)

        assert stale_request is not None

    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        # Simulate expiration of the original executor's lease.
        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    with coordinator.acquire_global_lock() as connection:
        recovered = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        # The old executor must not renew the replacement lease.
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="ownership has changed",
        ):
            coordinator.renew_lease(
                ownership=original,
                lock_connection=connection,
            )

        # The old executor must not pass ownership verification.
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="ownership has changed",
        ):
            coordinator.verify_ownership(
                ownership=original,
                lock_connection=connection,
            )

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Reject attempt registration using the outdated token.
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="ownership has changed",
        ):
            ingestion_service.ingest(stale_request)

        # The replacement executor must remain authorized.
        coordinator.verify_ownership(
            ownership=recovered,
            lock_connection=connection,
        )

    case.provider.fetch_candles.assert_not_called()

    with case.session_factory() as session:
        import_count = session.scalar(
            select(func.count(MarketDataImport.id)).where(
                MarketDataImport.series_id == case.series_id
            )
        )

        assert import_count == 0

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.progress.pending_windows == 3


def test_recovery_requires_global_downloader_lock(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent ownership takeover without downloader exclusivity."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        with case.session_factory.begin() as session:
            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None

            operation.lease_expires_at = session.scalar(
                text("SELECT clock_timestamp() - INTERVAL '1 second'")
            )

        # Release the advisory lock while keeping the connection open.
        connection.execute(text("SELECT pg_advisory_unlock_all()"))

        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="lock is no longer held",
        ):
            coordinator.recover_operation(
                operation_id=operation_id,
                lock_connection=connection,
            )

    # Confirm that unauthorized recovery changed nothing.
    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        assert operation.execution_token == original.execution_token


def test_recovery_rejects_pending_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Require normal acquisition for operations that never started."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="Only running historical operations",
        ):
            coordinator.recover_operation(
                operation_id=operation_id,
                lock_connection=connection,
            )

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.status == "pending"
        assert operation.execution_token is None
        assert operation.lease_expires_at is None


def test_recovery_rejects_second_takeover(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent replacing ownership immediately after successful recovery."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    with coordinator.acquire_global_lock() as connection:
        recovered = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    # A subsequent recovery must respect the replacement lease.
    with coordinator.acquire_global_lock() as connection:
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="lease has not expired",
        ):
            coordinator.recover_operation(
                operation_id=operation_id,
                lock_connection=connection,
            )

        coordinator.verify_ownership(
            ownership=recovered,
            lock_connection=connection,
        )


def _expire_recovery_test_lease(
    case: SimpleNamespace,
    operation_id: int,
) -> None:
    """Simulate expiration of a crashed executor's lease."""

    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )


def _reconcile_test_operation(
    case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    operation_id: int,
) -> HistoricalRecoveryResult:
    """Acquire replacement ownership and reconcile interrupted state."""

    _expire_recovery_test_lease(
        case,
        operation_id,
    )

    recovery_service = HistoricalRecoveryService(
        session_factory=case.session_factory,
        coordinator=coordinator,
    )

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        return recovery_service.reconcile(
            ownership=ownership,
            lock_connection=connection,
        )


@pytest.mark.parametrize(
    ("empty_response", "expected_status"),
    [
        (False, HistoricalWindowStatus.COMPLETED),
        (True, HistoricalWindowStatus.PARTIAL),
    ],
)
def test_recovery_preserves_committed_import(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    empty_response: bool,
    expected_status: HistoricalWindowStatus,
) -> None:
    """Recover committed imports without repeating provider requests."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: (
        [] if empty_response else [_make_window_candle(request)]
    )

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Commit the import but simulate a crash before window finalization.
        imported = ingestion.ingest(request)

    recovered = _reconcile_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert recovered.window_status is expected_status
    assert recovered.retry_action is None
    assert not recovered.requires_stop

    case.provider.fetch_candles.assert_called_once()

    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            imported.import_id,
        )

        assert record is not None
        assert record.execution_token == original.execution_token
        assert record.status == expected_status.value

        assert record.inserted_count == (0 if empty_response else 1)

        window = session.get(
            HistoricalIngestionWindow,
            recovered.window_id,
        )

        assert window is not None
        assert window.status == expected_status.value

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.import_id == record.id
            )
        )

        assert revision_count == (0 if empty_response else 1)


@pytest.mark.parametrize(
    ("max_attempts", "expected_status", "expected_action"),
    [
        (
            3,
            HistoricalWindowStatus.RETRY_WAIT,
            HistoricalRetryAction.RETRY,
        ),
        (
            1,
            HistoricalWindowStatus.FAILED,
            HistoricalRetryAction.EXHAUSTED,
        ),
    ],
)
def test_recovery_reconciles_abandoned_attempt(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    max_attempts: int,
    expected_status: HistoricalWindowStatus,
    expected_action: HistoricalRetryAction,
) -> None:
    """Recover interrupted attempts without resetting their budget."""

    case = registration_case

    operation_id = case.service.register_operation(
        replace(
            case.request,
            max_attempts_per_window=max_attempts,
            retry_base_delay_seconds=60,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Simulate a crash after registration but before retrieval.
        import_id, _ = ingestion._initialize_import(request)

    recovered = _reconcile_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert recovered.window_status is expected_status
    assert recovered.retry_action is expected_action

    case.provider.fetch_candles.assert_not_called()

    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "failed"
        assert record.failure_code == "execution_abandoned"
        assert record.attempt_number == 1
        assert record.execution_token == original.execution_token

        window = session.get(
            HistoricalIngestionWindow,
            recovered.window_id,
        )

        assert window is not None
        assert window.status == expected_status.value

        if expected_action is HistoricalRetryAction.RETRY:
            assert window.next_retry_at is not None
        else:
            assert window.next_retry_at is None

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.import_id == import_id
            )
        )

        assert revision_count == 0


@pytest.mark.parametrize(
    ("provider_error", "expected_action"),
    [
        (
            ProviderTimeoutError("Simulated timeout"),
            HistoricalRetryAction.RETRY,
        ),
        (
            UnsupportedProviderRequestError("Simulated unsupported request"),
            HistoricalRetryAction.FATAL,
        ),
        (
            ProviderRateLimitedError("Simulated HTTP 429"),
            HistoricalRetryAction.SUSPEND,
        ),
    ],
)
def test_recovery_reconciles_confirmed_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    provider_error: Exception,
    expected_action: HistoricalRetryAction,
) -> None:
    """Preserve the policy of previously committed provider failures."""

    case = registration_case
    case.provider.fetch_candles.side_effect = provider_error

    operation_id = case.service.register_operation(
        replace(
            case.request,
            retry_base_delay_seconds=60,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Commit a failed import without finalizing its window.
        imported = ingestion.ingest(request)

    if expected_action is HistoricalRetryAction.SUSPEND:
        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="requires manual investigation",
        ):
            _reconcile_test_operation(
                case,
                coordinator,
                operation_id,
            )

        expected_window = "running"

    else:
        result = _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

        assert result.retry_action is expected_action

        expected_window = (
            "retry_wait" if expected_action is HistoricalRetryAction.RETRY else "failed"
        )

    case.provider.fetch_candles.assert_called_once()

    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            imported.import_id,
        )

        assert record is not None
        assert record.status == "failed"
        assert record.execution_token == original.execution_token

        window = session.get(
            HistoricalIngestionWindow,
            record.window_id,
        )

        assert window is not None
        assert window.status == expected_window


def test_recovery_preserves_existing_retry_schedule(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Recover repeatedly without resetting a committed retry schedule."""

    case = registration_case

    operation_id = case.service.register_operation(
        replace(
            case.request,
            retry_base_delay_seconds=60,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Leave an interrupted running attempt.
        import_id, _ = ingestion._initialize_import(request)

    first = _reconcile_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert first.retry_action is HistoricalRetryAction.RETRY

    with case.session_factory() as session:
        window = session.get(
            HistoricalIngestionWindow,
            first.window_id,
        )

        assert window is not None
        scheduled_at = window.next_retry_at

    # Simulate another interruption after reconciliation committed.
    second = _reconcile_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert second.retry_action is HistoricalRetryAction.RETRY

    with case.session_factory() as session:
        window = session.get(
            HistoricalIngestionWindow,
            second.window_id,
        )

        assert window is not None
        assert window.next_retry_at == scheduled_at

        attempts = list(
            session.scalars(
                select(MarketDataImport).where(MarketDataImport.window_id == window.id)
            )
        )

        assert len(attempts) == 1
        assert attempts[0].id == import_id

    case.provider.fetch_candles.assert_not_called()


def test_recovery_restores_interrupted_stop_decision(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Recover retry exhaustion committed before operation finalization."""

    case = registration_case

    case.provider.fetch_candles.side_effect = ProviderTimeoutError(
        "Simulated exhausted retry budget"
    )

    operation_id = case.service.register_operation(
        replace(
            case.request,
            max_attempts_per_window=1,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        imported = ingestion.ingest(request)

        status, action = case.service._finalize_window(
            ownership=original,
            request=request,
            result=imported,
        )

        assert status is HistoricalWindowStatus.FAILED
        assert action is HistoricalRetryAction.EXHAUSTED

        # Simulate a crash before operation-level pausing.

    result = _reconcile_test_operation(
        case,
        coordinator,
        operation_id,
    )

    assert result.window_status is HistoricalWindowStatus.FAILED
    assert result.retry_action is HistoricalRetryAction.EXHAUSTED
    assert result.requires_stop

    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.progress.failed_windows == 1
    assert snapshot.progress.pending_windows == 2

    case.provider.fetch_candles.assert_called_once()


def test_recovery_rolls_back_abandonment_on_finalization_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback abandoned metadata if window reconciliation fails."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        import_id, _ = ingestion._initialize_import(request)

    original_finalize = HistoricalIngestionWindowRepository.finalize

    def finalize_then_fail(
        repository: HistoricalIngestionWindowRepository,
        **kwargs,
    ) -> None:
        """Perform a real window transition and then interrupt commit."""

        original_finalize(
            repository,
            **kwargs,
        )

        raise RuntimeError("Simulated recovery transaction failure")

    monkeypatch.setattr(
        HistoricalIngestionWindowRepository,
        "finalize",
        finalize_then_fail,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated recovery transaction failure",
    ):
        _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "running"
        assert record.failure_code is None

        window = session.get(
            HistoricalIngestionWindow,
            record.window_id,
        )

        assert window is not None
        assert window.status == "running"
        assert window.next_retry_at is None

    case.provider.fetch_candles.assert_not_called()


def test_public_execution_completes_pending_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Execute a newly registered operation through the public interface."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 3
    assert result.statistics.inserted_count == 3

    assert case.provider.fetch_candles.call_count == 3


def test_public_execution_preserves_terminal_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Return an existing terminal result without repeating downloads."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    first = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    case.provider.fetch_candles.reset_mock()

    second = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert second == first

    case.provider.fetch_candles.assert_not_called()


def test_public_execution_recovers_committed_import(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Resume interrupted execution without downloading committed data again."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Commit the first import without finalizing its window.
        imported = ingestion_service.ingest(request)

    _expire_recovery_test_lease(
        case,
        operation_id,
    )

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 3
    assert result.statistics.inserted_count == 3

    # One original request plus two remaining windows.
    assert case.provider.fetch_candles.call_count == 3

    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            imported.import_id,
        )

        assert record is not None
        assert record.execution_token == original.execution_token
        assert record.status == "completed"

        import_count = session.scalar(
            select(func.count(MarketDataImport.id)).where(
                MarketDataImport.series_id == case.series_id
            )
        )

        assert import_count == 3


def test_public_execution_honors_recovered_exhaustion(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Pause the operation when recovery finds an exhausted attempt budget."""

    case = registration_case

    operation_id = case.service.register_operation(
        replace(
            case.request,
            max_attempts_per_window=1,
            request_delay_seconds=0,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Crash after consuming the only allowed attempt.
        ingestion_service._initialize_import(request)

    _expire_recovery_test_lease(
        case,
        operation_id,
    )

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.PAUSED
    assert result.progress.failed_windows == 1
    assert result.progress.pending_windows == 2

    case.provider.fetch_candles.assert_not_called()


def test_public_execution_resumes_recovered_paused_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Resume remaining windows after recovery intentionally pauses execution."""

    case = registration_case

    operation_id = case.service.register_operation(
        replace(
            case.request,
            max_attempts_per_window=1,
            request_delay_seconds=0,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(original)

        assert request is not None

        ingestion_service = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Leave one abandoned attempt with no remaining budget.
        ingestion_service._initialize_import(request)

    _expire_recovery_test_lease(
        case,
        operation_id,
    )

    paused = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert paused.status is HistoricalOperationStatus.PAUSED

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    # Explicitly resume the intentionally paused operation.
    resumed = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert resumed.status is HistoricalOperationStatus.PARTIAL
    assert resumed.progress.completed_windows == 2
    assert resumed.progress.failed_windows == 1
    assert resumed.progress.remaining_windows == 0

    assert case.provider.fetch_candles.call_count == 2


def test_public_execution_rejects_unexpired_running_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent public execution from replacing a valid existing owner."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        original = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    with pytest.raises(
        HistoricalExecutionOwnershipError,
        match="lease has not expired",
    ):
        case.service.execute_operation(
            operation_id=operation_id,
            coordinator=coordinator,
        )

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token == original.execution_token

    case.provider.fetch_candles.assert_not_called()


def test_public_execution_rejects_unknown_operation(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reject execution of an operation that is not registered."""

    case = registration_case

    missing_operation_id = 9_223_372_036_854_775_807

    with pytest.raises(
        ImportLifecycleError,
        match="Historical operation does not exist",
    ):
        case.service.execute_operation(
            operation_id=missing_operation_id,
            coordinator=coordinator,
        )

    case.provider.fetch_candles.assert_not_called()


def _create_interrupted_attempt(
    case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    operation_id: int,
) -> tuple[HistoricalExecutionOwnership, int]:
    """Create a running attempt without completing its ingestion."""

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(ownership)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Simulate interruption immediately after attempt registration.
        import_id, _ = ingestion._initialize_import(request)

    return ownership, import_id


def test_recovery_rejects_missing_import_attempt(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reject a running window without its required import attempt."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    _, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    # Simulate an inconsistent running window with a missing attempt.
    with case.session_factory.begin() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None

        window_id = record.window_id

        session.delete(record)

    with pytest.raises(
        ImportLifecycleError,
        match="no import attempts",
    ):
        _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

    # Recovery must not create another attempt automatically.
    with case.session_factory() as session:
        window = session.get(
            HistoricalIngestionWindow,
            window_id,
        )

        assert window is not None
        assert window.status == "running"

        attempts = list(
            session.scalars(
                select(MarketDataImport).where(MarketDataImport.window_id == window_id)
            )
        )

        assert attempts == []

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rejects_unexpected_import_progress(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reject abandonment when an interrupted import contains progress."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    _, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    # Introduce unexpected metadata into the interrupted attempt.
    with case.session_factory.begin() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None

        record.received_count = 1

    with pytest.raises(
        ValueError,
        match="unexpected progress",
    ):
        _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

    # Preserve the suspicious evidence for investigation.
    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "running"
        assert record.received_count == 1
        assert record.failure_code is None

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rejects_unexpected_committed_revisions(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Preserve financial evidence instead of abandoning a written import."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    _, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    # Simulate financial writes committed outside the normal batch workflow.
    with case.session_factory.begin() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None

        candle = CandleInput(
            series_id=case.series_id,
            timeframe=record.timeframe,
            open_time=record.requested_start,
            open=Decimal("3900.00"),
            high=Decimal("3910.00"),
            low=Decimal("3890.00"),
            close=Decimal("3905.00"),
            volume=Decimal("10.00"),
            is_complete=True,
        )

        outcome = MarketCandleWriteService(session).save(
            candle=candle,
            import_id=import_id,
            accept_correction=False,
        )

        assert outcome == "inserted"

    with pytest.raises(
        ValueError,
        match="committed candle revisions",
    ):
        _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

    # Recovery must preserve the existing financial records.
    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "running"
        assert record.inserted_count == 0

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.import_id == import_id
            )
        )

        assert revision_count == 1

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rejects_inconsistent_revision_count(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Reject completed imports whose revision counts are inconsistent."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(ownership)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        imported = ingestion.ingest(request)

    # Introduce metadata claiming more writes than actually occurred.
    with case.session_factory.begin() as session:
        record = session.get(
            MarketDataImport,
            imported.import_id,
        )

        assert record is not None

        record.received_count = 2
        record.inserted_count = 2

    with pytest.raises(
        ImportLifecycleError,
        match="revision evidence is inconsistent",
    ):
        _reconcile_test_operation(
            case,
            coordinator,
            operation_id,
        )

    # The existing terminal import must remain unchanged by recovery.
    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            imported.import_id,
        )

        assert record is not None
        assert record.status == "completed"
        assert record.inserted_count == 2

        window = session.get(
            HistoricalIngestionWindow,
            record.window_id,
        )

        assert window is not None
        assert window.status == "running"

    case.provider.fetch_candles.assert_called_once()


def test_recovery_rejects_stale_ownership(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent an outdated executor from reconciling historical state."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    original, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    _expire_recovery_test_lease(case, operation_id)

    recovery = HistoricalRecoveryService(
        session_factory=case.session_factory,
        coordinator=coordinator,
    )

    with coordinator.acquire_global_lock() as connection:
        replacement = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        # Attempt reconciliation using the previous execution token.
        with pytest.raises(
            HistoricalExecutionOwnershipError,
            match="ownership has changed",
        ):
            recovery.reconcile(
                ownership=original,
                lock_connection=connection,
            )

        coordinator.verify_ownership(
            ownership=replacement,
            lock_connection=connection,
        )

    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "running"
        assert record.execution_token == original.execution_token

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rolls_back_after_global_lock_loss(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback reconciliation when global downloader ownership is lost."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    _, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    _expire_recovery_test_lease(case, operation_id)

    recovery = HistoricalRecoveryService(
        session_factory=case.session_factory,
        coordinator=coordinator,
    )

    original_finalize = HistoricalIngestionWindowRepository.finalize

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        def finalize_then_lose_lock(
            repository: HistoricalIngestionWindowRepository,
            **kwargs,
        ) -> HistoricalIngestionWindow:
            """Release the global lock after a real window transition."""

            window = original_finalize(
                repository,
                **kwargs,
            )

            # Simulate loss of exclusivity before transaction commit.
            connection.execute(text("SELECT pg_advisory_unlock_all()"))

            return window

        monkeypatch.setattr(
            HistoricalIngestionWindowRepository,
            "finalize",
            finalize_then_lose_lock,
        )

        with pytest.raises(
            HistoricalExecutionCoordinationError,
            match="lock is no longer held",
        ):
            recovery.reconcile(
                ownership=ownership,
                lock_connection=connection,
            )

    # Both the abandonment and window transition must roll back.
    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "running"
        assert record.failure_code is None

        window = session.get(
            HistoricalIngestionWindow,
            record.window_id,
        )

        assert window is not None
        assert window.status == "running"
        assert window.next_retry_at is None

    case.provider.fetch_candles.assert_not_called()


def test_recovery_rejects_competing_executor(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent concurrent executors from acquiring downloader ownership."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    _, _ = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    _expire_recovery_test_lease(case, operation_id)

    def competing_execution() -> HistoricalOperationResult:
        """Attempt public execution from a separate worker thread."""

        return case.service.execute_operation(
            operation_id=operation_id,
            coordinator=coordinator,
        )

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        # The competing executor uses its own database connection.
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(competing_execution)

            with pytest.raises(HistoricalDownloaderBusyError):
                future.result(timeout=10)

        coordinator.verify_ownership(
            ownership=ownership,
            lock_connection=connection,
        )

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token == ownership.execution_token

    case.provider.fetch_candles.assert_not_called()


def test_recovery_survives_repeated_ownership_takeover(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Recover an original attempt after multiple ownership generations."""

    case = registration_case

    operation_id = case.service.register_operation(case.request)

    original, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    _expire_recovery_test_lease(case, operation_id)

    # First recovery executor acquires ownership but crashes
    # before reconciling the original attempt.
    with coordinator.acquire_global_lock() as connection:
        first_recovery = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    _expire_recovery_test_lease(case, operation_id)

    recovery = HistoricalRecoveryService(
        session_factory=case.session_factory,
        coordinator=coordinator,
    )

    # A third execution generation completes reconciliation.
    with coordinator.acquire_global_lock() as connection:
        second_recovery = coordinator.recover_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        result = recovery.reconcile(
            ownership=second_recovery,
            lock_connection=connection,
        )

    tokens = {
        original.execution_token,
        first_recovery.execution_token,
        second_recovery.execution_token,
    }

    assert len(tokens) == 3
    assert result.window_status is HistoricalWindowStatus.RETRY_WAIT

    with case.session_factory() as session:
        record = session.get(MarketDataImport, import_id)

        assert record is not None
        assert record.status == "failed"
        assert record.failure_code == "execution_abandoned"

        # Preserve the original attempt's identity and ownership.
        assert record.attempt_number == 1
        assert record.execution_token == original.execution_token

    case.provider.fetch_candles.assert_not_called()


def test_public_execution_retries_abandoned_attempt(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Resume abandoned work using the remaining attempt budget."""

    case = registration_case

    operation_id = case.service.register_operation(
        replace(
            case.request,
            max_attempts_per_window=2,
            retry_base_delay_seconds=1,
            request_delay_seconds=0,
        )
    )

    original, import_id = _create_interrupted_attempt(
        case,
        coordinator,
        operation_id,
    )

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    _expire_recovery_test_lease(case, operation_id)

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 3
    assert result.statistics.inserted_count == 3

    # Three successful requests; abandonment occurred before retrieval.
    assert case.provider.fetch_candles.call_count == 3

    with case.session_factory() as session:
        original_attempt = session.get(
            MarketDataImport,
            import_id,
        )

        assert original_attempt is not None
        assert original_attempt.status == "failed"
        assert original_attempt.execution_token == original.execution_token

        attempts = list(
            session.scalars(
                select(MarketDataImport)
                .where(MarketDataImport.window_id == original_attempt.window_id)
                .order_by(MarketDataImport.attempt_number)
            )
        )

        assert len(attempts) == 2

        assert attempts[0].attempt_number == 1
        assert attempts[0].failure_code == "execution_abandoned"

        assert attempts[1].attempt_number == 2
        assert attempts[1].status == "completed"
        assert attempts[1].execution_token != original.execution_token

        candle_count = session.scalar(
            select(func.count(MarketCandle.id)).where(
                MarketCandle.series_id == case.series_id
            )
        )

        assert candle_count == 3


def test_public_execution_stops_after_recovered_fatal_failure(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Prevent additional downloads after recovering a fatal import."""

    case = registration_case

    case.provider.fetch_candles.side_effect = UnsupportedProviderRequestError(
        "Simulated fatal provider failure"
    )

    operation_id = case.service.register_operation(case.request)

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        request = case.service._select_next_window(ownership)

        assert request is not None

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Persist the fatal outcome before simulating a crash.
        ingestion.ingest(request)

    _expire_recovery_test_lease(case, operation_id)

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.FAILED
    assert result.progress.failed_windows == 1
    assert result.progress.pending_windows == 2

    # No additional provider requests are permitted.
    case.provider.fetch_candles.assert_called_once()

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None


def test_recovery_finalizes_all_completed_windows(
    registration_case: SimpleNamespace,
    coordinator: HistoricalExecutionCoordinator,
) -> None:
    """Finalize an interrupted operation without refetching completed windows."""

    case = registration_case

    case.provider.fetch_candles.side_effect = lambda request: [
        _make_window_candle(request)
    ]

    operation_id = case.service.register_operation(
        replace(
            case.request,
            request_delay_seconds=0,
        )
    )

    with coordinator.acquire_global_lock() as connection:
        ownership = coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

        ingestion = MarketDataIngestionService(
            session_factory=case.session_factory,
            provider=case.provider,
            allow_orchestrated_execution=True,
        )

        # Complete each window without finalizing the parent operation.
        while True:
            request = case.service._select_next_window(ownership)

            if request is None:
                break

            imported = ingestion.ingest(request)

            status, action = case.service._finalize_window(
                ownership=ownership,
                request=request,
                result=imported,
            )

            assert status is HistoricalWindowStatus.COMPLETED
            assert action is None

    # Simulate a crash immediately before operation finalization.
    snapshot = case.service.get_snapshot(operation_id)

    assert snapshot is not None
    assert snapshot.status == HistoricalOperationStatus.RUNNING
    assert snapshot.progress.completed_windows == 3

    _expire_recovery_test_lease(case, operation_id)

    result = case.service.execute_operation(
        operation_id=operation_id,
        coordinator=coordinator,
    )

    assert result.status is HistoricalOperationStatus.COMPLETED
    assert result.progress.completed_windows == 3
    assert result.statistics.inserted_count == 3

    # Recovery must not download any completed window again.
    assert case.provider.fetch_candles.call_count == 3

    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None
