from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    HistoricalExecutionOwnershipError,
    ImportLifecycleError,
    MarketDataIngestionError,
    PersistenceCommitUncertainError,
    ProviderTimeoutError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationStatus,
    HistoricalWindowPlan,
    HistoricalWindowStatus,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionExecutionContext,
    IngestionFailureCode,
    IngestionRequest,
)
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
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)


@contextmanager
def _transaction(engine: Engine) -> Iterator[Session]:
    """Provide an independent transaction with bounded database waits."""

    with Session(
        engine,
        autoflush=False,
        expire_on_commit=False,
    ) as session:
        with session.begin():
            # Prevent indefinitely blocked concurrency tests.
            session.execute(text("SET LOCAL lock_timeout = '5s'"))

            session.execute(text("SET LOCAL statement_timeout = '10s'"))

            yield session


@pytest.fixture
def committed_operation(
    test_engine: Engine,
) -> Iterator[SimpleNamespace]:
    """Create committed historical records visible to independent sessions."""

    suffix = uuid4().hex[:10]

    with _transaction(test_engine) as session:
        instrument = Instrument(
            symbol=f"T/{suffix}",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Historical Concurrency Test",
        )

        source = MarketDataSource(
            code=f"concurrency_{suffix}",
            name="Historical Concurrency Source",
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

        start = datetime(2026, 11, 16, tzinfo=timezone.utc)

        market_request = MarketDataRequest(
            instrument=instrument.symbol,
            feed_code="default",
            timeframe=Timeframe.H1,
            quote_type=QuoteType.BID,
            start_time=start,
            end_time=start + timedelta(days=1),
        )

        request = HistoricalIngestionRequest(
            market_request=market_request,
            window_days=1,
        )

        operation = HistoricalIngestionOperationRepository(session).create(
            series_id=series.id,
            request=request,
        )

        windows = HistoricalIngestionWindowRepository(session).register_plan(
            operation=operation,
            plans=[
                HistoricalWindowPlan(
                    window_number=1,
                    market_request=market_request,
                )
            ],
        )

        case = SimpleNamespace(
            instrument_id=instrument.id,
            source_id=source.id,
            series_id=series.id,
            operation_id=operation.id,
            window_id=windows[0].id,
        )

    # The setup transaction has committed before the tests begin.
    try:
        yield case

    finally:
        # Remove only fixture-owned records in foreign-key-safe order.
        with _transaction(test_engine) as session:
            session.execute(
                delete(MarketDataImport).where(
                    MarketDataImport.window_id == case.window_id
                )
            )

            session.execute(
                delete(HistoricalIngestionWindow).where(
                    HistoricalIngestionWindow.id == case.window_id
                )
            )

            session.execute(
                delete(HistoricalIngestionOperation).where(
                    HistoricalIngestionOperation.id == case.operation_id
                )
            )

            session.execute(
                delete(MarketDataSeries).where(MarketDataSeries.id == case.series_id)
            )

            session.execute(
                delete(MarketDataSource).where(MarketDataSource.id == case.source_id)
            )

            session.execute(
                delete(Instrument).where(Instrument.id == case.instrument_id)
            )


def _acquire_operation(
    engine: Engine,
    operation_id: int,
) -> UUID:
    """Acquire and commit execution ownership in an independent session."""

    token = uuid4()

    with _transaction(engine) as session:
        repository = HistoricalIngestionOperationRepository(session)

        operation = repository.get_by_id(operation_id)

        assert operation is not None

        repository.mark_running(
            operation,
            execution_token=token,
            lease_seconds=120,
        )

    return token


def _start_attempt(
    session: Session,
    case: SimpleNamespace,
    token: UUID,
) -> MarketDataImport:
    """Start a window and create its running import in one transaction."""

    window_repository = HistoricalIngestionWindowRepository(session)

    import_repository = MarketDataImportRepository(session)

    window_repository.mark_running(
        operation_id=case.operation_id,
        window_id=case.window_id,
        execution_token=token,
    )

    record = import_repository.create_for_window(
        operation_id=case.operation_id,
        window_id=case.window_id,
        execution_token=token,
    )

    import_repository.mark_running(record)

    return record


def test_two_executors_cannot_acquire_same_operation(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Allow exactly one concurrent executor to acquire ownership."""

    case = committed_operation
    barrier = Barrier(2)

    def acquire_in_worker(token: UUID) -> UUID | None:
        """Attempt ownership acquisition from an independent transaction."""

        try:
            with _transaction(test_engine) as session:
                repository = HistoricalIngestionOperationRepository(session)

                operation = repository.get_by_id(case.operation_id)

                assert operation is not None
                assert operation.status == "pending"

                # Both workers read pending before either acquires ownership.
                barrier.wait(timeout=10)

                repository.mark_running(
                    operation,
                    execution_token=token,
                )

            return token

        except ValueError as error:
            # Reject only the expected lifecycle conflict.
            assert str(error) == ("Only pending or paused operations can be started")

            return None

    tokens = [uuid4(), uuid4()]

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(acquire_in_worker, token) for token in tokens]

        results = [future.result(timeout=20) for future in futures]

    winners = [result for result in results if result is not None]

    assert len(winners) == 1
    assert results.count(None) == 1

    # Verify the winning token was actually committed.
    with _transaction(test_engine) as session:
        operation = session.get(
            HistoricalIngestionOperation,
            case.operation_id,
        )

        assert operation is not None
        assert operation.status == "running"
        assert operation.execution_token == winners[0]


def test_ownership_acquisition_is_rolled_back(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Allow a new executor to acquire ownership after rollback."""

    case = committed_operation
    abandoned_token = uuid4()

    # Simulate a failure before the ownership transaction commits.
    with pytest.raises(RuntimeError, match="Simulated rollback"):
        with _transaction(test_engine) as session:
            repository = HistoricalIngestionOperationRepository(session)

            operation = repository.get_by_id(case.operation_id)

            assert operation is not None

            repository.mark_running(
                operation,
                execution_token=abandoned_token,
            )

            assert operation.status == "running"

            raise RuntimeError("Simulated rollback")

    # Read the operation through an independent connection.
    with _transaction(test_engine) as session:
        operation = session.get(
            HistoricalIngestionOperation,
            case.operation_id,
        )

        assert operation is not None
        assert operation.status == "pending"
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.started_at is None

    # Ownership can be safely acquired after the failed transaction.
    new_token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    assert new_token != abandoned_token

    with _transaction(test_engine) as session:
        operation = session.get(
            HistoricalIngestionOperation,
            case.operation_id,
        )

        assert operation is not None
        assert operation.execution_token == new_token
        assert operation.status == "running"


def test_previous_executor_cannot_authorize_new_work(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Reject the previous execution token after pause and resume."""

    case = committed_operation

    old_token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    # Stop the previous execution session.
    with _transaction(test_engine) as session:
        repository = HistoricalIngestionOperationRepository(session)

        repository.stop(
            operation_id=case.operation_id,
            execution_token=old_token,
            status=HistoricalOperationStatus.PAUSED,
            reason="Concurrency test pause",
        )

    # Resume from an independent execution session.
    new_token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    assert old_token != new_token

    with pytest.raises(ValueError, match="ownership has changed"):
        with _transaction(test_engine) as session:
            repository = HistoricalIngestionWindowRepository(session)

            repository.mark_running(
                operation_id=case.operation_id,
                window_id=case.window_id,
                execution_token=old_token,
            )

    # Confirm the rejected executor made no persisted changes.
    with _transaction(test_engine) as session:
        window = session.get(
            HistoricalIngestionWindow,
            case.window_id,
        )

        operation = session.get(
            HistoricalIngestionOperation,
            case.operation_id,
        )

        assert window is not None
        assert operation is not None

        assert window.status == "pending"
        assert operation.execution_token == new_token

    # Verify the current owner can still start execution.
    with _transaction(test_engine) as session:
        record = _start_attempt(
            session,
            case,
            new_token,
        )

        assert record.execution_token == new_token
        assert record.attempt_number == 1
        assert record.status == "running"


def test_window_and_attempt_registration_rollback_atomically(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Rollback both window activation and attempt registration together."""

    case = committed_operation

    token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    with pytest.raises(RuntimeError, match="Simulated rollback"):
        with _transaction(test_engine) as session:
            record = _start_attempt(
                session,
                case,
                token,
            )

            assert record.attempt_number == 1
            assert record.status == "running"

            # Simulate a crash before committing attempt registration.
            raise RuntimeError("Simulated rollback")

    # Confirm that neither change survived the transaction rollback.
    with _transaction(test_engine) as session:
        window = session.get(
            HistoricalIngestionWindow,
            case.window_id,
        )

        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert window is not None
        assert window.status == "pending"
        assert window.started_at is None
        assert attempts == []

    # A new attempt must begin at number one.
    with _transaction(test_engine) as session:
        record = _start_attempt(
            session,
            case,
            token,
        )

        assert record.attempt_number == 1


def test_concurrent_attempt_registration_creates_one_attempt(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Prevent two independent transactions from creating active attempts."""

    case = committed_operation

    token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    # Prepare a running window without an import for this contention test.
    with _transaction(test_engine) as session:
        repository = HistoricalIngestionWindowRepository(session)

        repository.mark_running(
            operation_id=case.operation_id,
            window_id=case.window_id,
            execution_token=token,
        )

    barrier = Barrier(2)

    def create_in_worker() -> int | None:
        """Compete to register an import for the same running window."""

        barrier.wait(timeout=10)

        try:
            with _transaction(test_engine) as session:
                repository = MarketDataImportRepository(session)

                record = repository.create_for_window(
                    operation_id=case.operation_id,
                    window_id=case.window_id,
                    execution_token=token,
                )

                repository.mark_running(record)

                import_id = record.id

            return import_id

        except ValueError as error:
            assert str(error) == ("Historical window already has an active attempt")

            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(create_in_worker) for _ in range(2)]

        results = [future.result(timeout=20) for future in futures]

    successful = [result for result in results if result is not None]

    assert len(successful) == 1
    assert results.count(None) == 1

    # Read the durable attempt history from an independent transaction.
    with _transaction(test_engine) as session:
        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert len(attempts) == 1
        assert attempts[0].id == successful[0]
        assert attempts[0].attempt_number == 1
        assert attempts[0].status == "running"
        assert attempts[0].execution_token == token


def test_progress_reader_only_sees_committed_changes(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> None:
    """Ensure progress excludes another transaction's uncommitted updates."""

    case = committed_operation

    token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    # Keep a reader transaction open across the writer's commit.
    with _transaction(test_engine) as reader_session:
        reader = HistoricalIngestionProgressRepository(reader_session)

        initial = reader.get_snapshot(case.operation_id)

        assert initial is not None
        assert initial.progress.pending_windows == 1
        assert initial.statistics.received_count == 0

        # Execute changes in a separate database connection.
        with _transaction(test_engine) as writer_session:
            record = _start_attempt(
                writer_session,
                case,
                token,
            )

            # Simulate durable processing counters for reporting tests.
            record.received_count = 24
            record.inserted_count = 24

            writer_session.flush()

            import_repository = MarketDataImportRepository(writer_session)

            import_repository.mark_completed(record)

            window_repository = HistoricalIngestionWindowRepository(writer_session)

            window_repository.finalize(
                operation_id=case.operation_id,
                window_id=case.window_id,
                execution_token=token,
                status=HistoricalWindowStatus.COMPLETED,
            )

            operation_repository = HistoricalIngestionOperationRepository(
                writer_session
            )

            operation_repository.stop(
                operation_id=case.operation_id,
                execution_token=token,
                status=HistoricalOperationStatus.COMPLETED,
            )

            # The writer has flushed but not committed.
            uncommitted = reader.get_snapshot(case.operation_id)

            assert uncommitted is not None
            assert uncommitted.status == HistoricalOperationStatus.RUNNING
            assert uncommitted.progress.pending_windows == 1
            assert uncommitted.progress.completed_windows == 0
            assert uncommitted.statistics.received_count == 0

        # The writer has now committed its complete transaction.
        committed = reader.get_snapshot(case.operation_id)

        assert committed is not None
        assert committed.status == HistoricalOperationStatus.COMPLETED
        assert committed.progress.pending_windows == 0
        assert committed.progress.completed_windows == 1
        assert committed.progress.progress_percentage == 100
        assert committed.statistics.received_count == 24
        assert committed.statistics.inserted_count == 24


@pytest.fixture
def orchestrated_case(
    test_engine: Engine,
    committed_operation: SimpleNamespace,
) -> Iterator[SimpleNamespace]:
    """Prepare a committed operation and controlled ingestion provider."""

    case = committed_operation

    token = _acquire_operation(
        test_engine,
        case.operation_id,
    )

    with _transaction(test_engine) as session:
        instrument = session.get(
            Instrument,
            case.instrument_id,
        )

        source = session.get(
            MarketDataSource,
            case.source_id,
        )

        window = session.get(
            HistoricalIngestionWindow,
            case.window_id,
        )

        assert instrument is not None
        assert source is not None
        assert window is not None

        market_request = MarketDataRequest(
            instrument=instrument.symbol,
            feed_code="default",
            timeframe=Timeframe.H1,
            quote_type=QuoteType.BID,
            start_time=window.requested_start,
            end_time=window.requested_end,
        )

        provider_code = source.code

    request = IngestionRequest(
        market_request=market_request,
        execution_context=IngestionExecutionContext(
            window_id=case.window_id,
            execution_token=token,
        ),
    )

    # Use valid financial data without contacting Dukascopy.
    candle = ProviderCandle(
        open_time=market_request.start_time,
        open=Decimal("2600.00"),
        high=Decimal("2605.00"),
        low=Decimal("2595.00"),
        close=Decimal("2602.00"),
        volume=Decimal("10.00"),
        is_complete=True,
    )

    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = provider_code
    provider.fetch_candles.return_value = [candle]

    factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    service = MarketDataIngestionService(
        session_factory=factory,
        provider=provider,
        allow_orchestrated_execution=True,
    )

    try:
        yield SimpleNamespace(
            operation_id=case.operation_id,
            window_id=case.window_id,
            series_id=case.series_id,
            token=token,
            request=request,
            provider=provider,
            candle=candle,
            session_factory=factory,
            service=service,
        )

    finally:
        # Remove candle revisions before their parent candles.
        # The existing committed-operation fixture handles other records.
        with _transaction(test_engine) as session:
            candle_ids = select(MarketCandle.id).where(
                MarketCandle.series_id == case.series_id
            )

            session.execute(
                delete(MarketCandleRevision).where(
                    MarketCandleRevision.candle_id.in_(candle_ids)
                )
            )

            session.execute(
                delete(MarketCandle).where(MarketCandle.series_id == case.series_id)
            )


def _assert_no_orchestrated_candles(
    engine: Engine,
    series_id: int,
) -> None:
    """Verify that an unauthorized or rolled-back batch wrote no candles."""

    with _transaction(engine) as session:
        candle_id = session.scalar(
            select(MarketCandle.id).where(MarketCandle.series_id == series_id).limit(1)
        )

        assert candle_id is None


def test_orchestrated_ingestion_persists_linked_attempt(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
) -> None:
    """Persist authorized candles and their historical import association."""

    case = orchestrated_case

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.received_count == 1
    assert result.inserted_count == 1
    assert result.failure_code is None

    case.provider.fetch_candles.assert_called_once_with(case.request.market_request)

    with _transaction(test_engine) as session:
        record = session.get(
            MarketDataImport,
            result.import_id,
        )

        window = session.get(
            HistoricalIngestionWindow,
            case.window_id,
        )

        candle = session.scalar(
            select(MarketCandle).where(MarketCandle.series_id == case.series_id)
        )

        assert record is not None
        assert window is not None
        assert candle is not None

        assert record.window_id == case.window_id
        assert record.execution_token == case.token
        assert record.attempt_number == 1
        assert record.status == "completed"

        # Window finalization belongs to the orchestrator.
        assert window.status == "running"

        assert candle.close == case.candle.close

        revision = session.scalar(
            select(MarketCandleRevision).where(
                MarketCandleRevision.candle_id == candle.id
            )
        )

        assert revision is not None
        assert revision.revision_number == 1
        assert revision.import_id == result.import_id


def test_orchestrated_ingestion_is_disabled_by_default(
    orchestrated_case: SimpleNamespace,
) -> None:
    """Reject historical execution without explicit service enablement."""

    case = orchestrated_case

    service = MarketDataIngestionService(
        session_factory=case.session_factory,
        provider=case.provider,
    )

    with pytest.raises(
        MarketDataIngestionError,
        match="Historical orchestrated ingestion is not supported yet",
    ):
        service.ingest(case.request)

    case.provider.fetch_candles.assert_not_called()


def test_orchestrated_ingestion_rejects_invalid_token(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
) -> None:
    """Reject unauthorized execution before registering an import."""

    case = orchestrated_case

    request = replace(
        case.request,
        execution_context=IngestionExecutionContext(
            window_id=case.window_id,
            execution_token=uuid4(),
        ),
    )

    with pytest.raises(
        HistoricalExecutionOwnershipError,
        match="ownership has changed",
    ):
        case.service.ingest(request)

    case.provider.fetch_candles.assert_not_called()

    with _transaction(test_engine) as session:
        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert attempts == []


@pytest.mark.parametrize(
    "mismatch",
    ["correction_policy", "historical_range"],
)
def test_orchestrated_ingestion_rejects_configuration_mismatch(
    orchestrated_case: SimpleNamespace,
    mismatch: str,
) -> None:
    """Prevent execution that differs from the persisted configuration."""

    case = orchestrated_case

    if mismatch == "correction_policy":
        request = replace(
            case.request,
            accept_correction=True,
        )
    else:
        request = replace(
            case.request,
            market_request=replace(
                case.request.market_request,
                end_time=(case.request.market_request.end_time - timedelta(hours=1)),
            ),
        )

    with pytest.raises(
        ImportLifecycleError,
        match="persisted configuration",
    ):
        case.service.ingest(request)

    case.provider.fetch_candles.assert_not_called()


@pytest.mark.parametrize(
    "provider_fails",
    [False, True],
)
def test_orchestrated_ingestion_rejects_expired_owner_after_fetch(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
    provider_fails: bool,
) -> None:
    """Reject candle writes and failure finalization after lease expiry."""

    case = orchestrated_case

    def fetch_after_expiration(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Simulate lease expiry during external provider retrieval."""

        assert request == case.request.market_request

        # Change the lease through an independent transaction.
        with _transaction(test_engine) as session:
            operation = session.get(
                HistoricalIngestionOperation,
                case.operation_id,
            )

            assert operation is not None

            operation.lease_expires_at = datetime.now(timezone.utc) - timedelta(
                seconds=1
            )

            session.flush()

        if provider_fails:
            raise ProviderTimeoutError("Simulated provider timeout after lease expiry")

        return [case.candle]

    case.provider.fetch_candles.side_effect = fetch_after_expiration

    with pytest.raises(
        HistoricalExecutionOwnershipError,
        match="lease has expired",
    ):
        case.service.ingest(case.request)

    _assert_no_orchestrated_candles(
        test_engine,
        case.series_id,
    )

    with _transaction(test_engine) as session:
        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert len(attempts) == 1

        # The expired owner must not finalize the import.
        assert attempts[0].status == "running"
        assert attempts[0].received_count == 0
        assert attempts[0].failure_code is None
        assert attempts[0].finished_at is None


def test_orchestrated_ingestion_persists_provider_failure_code(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
) -> None:
    """Persist a machine-readable classification for an authorized failure."""

    case = orchestrated_case

    case.provider.fetch_candles.side_effect = ProviderTimeoutError(
        "Simulated provider timeout"
    )

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.failure_code == (IngestionFailureCode.PROVIDER_TIMEOUT)

    assert result.received_count == 0

    with _transaction(test_engine) as session:
        record = session.get(
            MarketDataImport,
            result.import_id,
        )

        assert record is not None
        assert record.status == "failed"
        assert record.failure_code == "provider_timeout"


def test_orchestrated_initialization_rolls_back_window_activation(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback window activation when linked import registration fails."""

    case = orchestrated_case

    def reject_registration(
        self: MarketDataImportRepository,
        **kwargs: object,
    ) -> MarketDataImport:
        """Simulate failure during import attempt registration."""

        raise RuntimeError("Simulated attempt registration failure")

    monkeypatch.setattr(
        MarketDataImportRepository,
        "create_for_window",
        reject_registration,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated attempt registration failure",
    ):
        case.service.ingest(case.request)

    case.provider.fetch_candles.assert_not_called()

    with _transaction(test_engine) as session:
        window = session.get(
            HistoricalIngestionWindow,
            case.window_id,
        )

        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert window is not None
        assert window.status == "pending"
        assert window.started_at is None
        assert attempts == []


def test_orchestrated_persistence_failure_rolls_back_candles(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback financial writes before recording a confirmed failure."""

    case = orchestrated_case

    original_write_batch = case.service._write_batch

    def fail_after_write(
        session: Session,
        candles: list,
        *,
        import_id: int,
        accept_correction: bool,
    ) -> tuple[int, int, int]:
        """Inject a database failure after actual candle writes."""

        original_write_batch(
            session,
            candles,
            import_id=import_id,
            accept_correction=accept_correction,
        )

        raise OperationalError(
            "Simulated persistence failure",
            {},
            RuntimeError("Simulated database error"),
        )

    monkeypatch.setattr(
        case.service,
        "_write_batch",
        fail_after_write,
    )

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.failure_code == (IngestionFailureCode.PERSISTENCE_FAILED)

    assert result.received_count == 1
    assert result.processed_count == 0

    _assert_no_orchestrated_candles(
        test_engine,
        case.series_id,
    )

    with _transaction(test_engine) as session:
        record = session.get(
            MarketDataImport,
            result.import_id,
        )

        assert record is not None

        assert record.status == "failed"
        assert record.failure_code == "persistence_failed"
        assert record.inserted_count == 0
        assert record.last_committed_open_time is None


def test_orchestrated_ingestion_recovers_committed_result(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recover a committed result without downloading the window twice."""

    case = orchestrated_case

    original_persist_batch = case.service._persist_batch

    def persist_then_lose_confirmation(
        candles: list,
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
    ):
        """Simulate a lost response after successful persistence commit."""

        result = original_persist_batch(
            candles,
            import_id=import_id,
            series_id=series_id,
            request=request,
        )

        raise PersistenceCommitUncertainError(expected_result=result)

    monkeypatch.setattr(
        case.service,
        "_persist_batch",
        persist_then_lose_confirmation,
    )

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.inserted_count == 1
    assert result.failure_code is None

    case.provider.fetch_candles.assert_called_once()

    with _transaction(test_engine) as session:
        attempts = MarketDataImportRepository(session).list_for_window(case.window_id)

        assert len(attempts) == 1
        assert attempts[0].status == "completed"

        candles = list(
            session.scalars(
                select(MarketCandle).where(MarketCandle.series_id == case.series_id)
            )
        )

        assert len(candles) == 1


def test_orchestrated_persistence_holds_operation_lock(
    test_engine: Engine,
    orchestrated_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Protect operation ownership throughout candle persistence."""

    case = orchestrated_case

    original_write_batch = case.service._write_batch

    def write_with_lock_verification(
        session: Session,
        candles: list,
        *,
        import_id: int,
        accept_correction: bool,
    ) -> tuple[int, int, int]:
        """Verify that another transaction cannot lock the operation."""

        # Perform actual candle and revision writes.
        outcomes = original_write_batch(
            session,
            candles,
            import_id=import_id,
            accept_correction=accept_correction,
        )

        # Attempt to acquire the operation lock through
        # an independent PostgreSQL connection.
        with pytest.raises(OperationalError) as captured:
            with _transaction(test_engine) as competing_session:
                competing_session.execute(text("SET LOCAL lock_timeout = '200ms'"))

                repository = HistoricalIngestionOperationRepository(competing_session)

                repository.get_by_id_for_update(case.operation_id)

        # PostgreSQL SQLSTATE 55P03 means lock not available.
        assert captured.value.orig.sqlstate == "55P03"

        return outcomes

    monkeypatch.setattr(
        case.service,
        "_write_batch",
        write_with_lock_verification,
    )

    # Execute the actual historical ingestion pipeline.
    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.inserted_count == 1

    # After persistence commits, the operation lock
    # must be available to an independent transaction.
    with _transaction(test_engine) as session:
        repository = HistoricalIngestionOperationRepository(session)

        operation = repository.get_by_id_for_update(case.operation_id)

        assert operation is not None
        assert operation.status == "running"
        assert operation.execution_token == case.token

        record = session.get(
            MarketDataImport,
            result.import_id,
        )

        assert record is not None
        assert record.status == "completed"
        assert record.inserted_count == 1
