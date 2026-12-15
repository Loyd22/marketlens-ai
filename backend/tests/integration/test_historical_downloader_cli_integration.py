import os
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from multiprocessing import get_context
from multiprocessing.synchronize import Event as ProcessEvent
from threading import Event
from time import monotonic, perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import sessionmaker

from app.cli import historical_downloader as cli
from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
)
from app.market_data.exceptions import (
    HistoricalDownloaderBusyError,
    ProviderTimeoutError,
    UnsupportedProviderRequestError,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalOperationStatus,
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
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalIngestionProgressRepository,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
)


def _fetch_test_candles(
    request: MarketDataRequest,
) -> list[ProviderCandle]:
    """Return deterministic candle data for one historical window."""

    return [
        ProviderCandle(
            open_time=request.start_time,
            open=Decimal("3900.00"),
            high=Decimal("3910.00"),
            low=Decimal("3890.00"),
            close=Decimal("3905.00"),
            volume=Decimal("10.00"),
            is_complete=True,
        )
    ]


def _fetch_dense_m1_candles(
    request: MarketDataRequest,
) -> list[ProviderCandle]:
    """Generate one synthetic candle per minute in the requested interval."""

    candles: list[ProviderCandle] = []

    current_time = request.start_time

    # Generate a dense, chronological M1 workload.
    while current_time < request.end_time:
        candles.append(
            ProviderCandle(
                open_time=current_time,
                open=Decimal("3900.00"),
                high=Decimal("3910.00"),
                low=Decimal("3890.00"),
                close=Decimal("3905.00"),
                volume=Decimal("10.00"),
                is_complete=True,
            )
        )

        current_time += timedelta(minutes=1)

    return candles


def _run_interruptible_downloader(
    database_url: URL,
    operation_id: int,
    series_id: int,
    provider_code: str,
    second_window_started: ProcessEvent,
) -> None:
    """Run an isolated downloader that blocks during its second fetch."""

    # Reject unsafe database configuration before connecting.
    if database_url.database != "marketlens_test":
        raise RuntimeError("Child process requires the test database")

    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )

    try:
        factory = sessionmaker(
            bind=engine,
            autoflush=False,
            expire_on_commit=False,
        )

        # Independently verify the database and operation identity.
        with factory() as session:
            actual_database = session.scalar(text("SELECT current_database()"))

            if actual_database != "marketlens_test":
                raise RuntimeError("Unsafe child process database")

            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            if operation is None or operation.series_id != series_id:
                raise RuntimeError("Unexpected child process operation")

        # Configure deterministic provider behavior.
        provider = Mock(spec=MarketDataProvider)
        provider.provider_code = provider_code

        fetch_count = 0

        def fetch(
            request: MarketDataRequest,
        ) -> list[ProviderCandle]:
            """Block the second fetch until the parent terminates us."""

            nonlocal fetch_count

            fetch_count += 1

            if fetch_count == 2:
                # Notify the parent that the interruption point is ready.
                second_window_started.set()

                # Block without consuming CPU unnecessarily.
                Event().wait(timeout=120)

                raise RuntimeError("Parent did not terminate the child process")

            return _fetch_test_candles(request)

        provider.fetch_candles.side_effect = fetch

        settings = SimpleNamespace(
            postgres_host="localhost",
            postgres_db="marketlens_test",
            dukascopy_max_request_days=7,
        )

        # Windows child processes require their own dependency patches.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(cli, "get_settings", lambda: settings)

            patch.setattr(cli, "get_session_factory", lambda: factory)

            patch.setattr(cli, "get_engine", lambda: engine)

            patch.setattr(
                cli,
                "DukascopyProvider",
                Mock(return_value=provider),
            )

            patch.setattr(cli, "_ALLOWED_DATABASE", "marketlens_test")

            # Execute using the same public CLI as the parent.
            exit_code = _execute_operation(operation_id)

            raise SystemExit(exit_code)

    finally:
        engine.dispose()


@pytest.fixture
def cli_case(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SimpleNamespace]:
    """Configure isolated CLI dependencies and committed test identities."""

    factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    # Independently verify the database before creating test records.
    with factory() as session:
        actual_database = session.scalar(text("SELECT current_database()"))

        if actual_database != "marketlens_test":
            raise RuntimeError(
                "Refusing to run CLI integration tests against a non-test database"
            )

    # Generate unique identities owned exclusively by this test.
    suffix = uuid4().hex[:10]
    symbol = f"T/{suffix}"
    source_code = f"cli_{suffix}"

    with factory.begin() as session:
        instrument = Instrument(
            symbol=symbol,
            base_currency="XAU",
            quote_currency="USD",
            display_name="Historical CLI Test",
        )

        source = MarketDataSource(
            code=source_code,
            name="Historical CLI Test Provider",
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

    try:
        # Prevent real network requests during integration testing.
        provider = Mock(spec=MarketDataProvider)
        provider.provider_code = source_code
        provider.fetch_candles.side_effect = _fetch_test_candles

        settings = SimpleNamespace(
            postgres_host="localhost",
            postgres_db="marketlens_test",
            dukascopy_max_request_days=7,
        )

        # Substitute test dependencies without changing production code.
        monkeypatch.setattr(cli, "get_settings", lambda: settings)

        monkeypatch.setattr(cli, "get_session_factory", lambda: factory)

        monkeypatch.setattr(cli, "get_engine", lambda: test_engine)

        monkeypatch.setattr(cli, "DukascopyProvider", Mock(return_value=provider))

        monkeypatch.setattr(cli, "_INSTRUMENT", symbol)
        monkeypatch.setattr(cli, "_PROVIDER_CODE", source_code)

        # Permit the isolated database only within this test.
        monkeypatch.setattr(cli, "_ALLOWED_DATABASE", "marketlens_test")

        yield SimpleNamespace(
            session_factory=factory,
            provider=provider,
            series_id=series_id,
            instrument_id=instrument_id,
            source_id=source_id,
            engine=test_engine,
        )

    finally:
        # Remove only records belonging to this test's financial series.
        with factory.begin() as session:
            actual_database = session.scalar(text("SELECT current_database()"))

            if actual_database != "marketlens_test":
                raise RuntimeError("Refusing unsafe CLI test cleanup")

            candle_ids = select(MarketCandle.id).where(
                MarketCandle.series_id == series_id
            )

            operation_ids = select(HistoricalIngestionOperation.id).where(
                HistoricalIngestionOperation.series_id == series_id
            )

            # Delete revisions before their parent candles and imports.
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

            # Delete historical windows before their parent operations.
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

            # Remove the isolated financial identities.
            session.execute(
                delete(MarketDataSeries).where(MarketDataSeries.id == series_id)
            )

            session.execute(
                delete(MarketDataSource).where(MarketDataSource.id == source_id)
            )

            session.execute(delete(Instrument).where(Instrument.id == instrument_id))


def _register_operation(
    case: SimpleNamespace,
    *,
    max_attempts: int = 3,
    timeframe: str = "H1",
    start: str = "2026-11-01",
    end: str = "2026-11-21",
) -> int:
    """Register a configurable historical operation through the real CLI."""

    # Preserve existing defaults while supporting larger workloads.
    exit_code = cli.main(
        [
            "register",
            "--timeframe",
            timeframe,
            "--start",
            start,
            "--end",
            end,
            "--expected-database",
            "marketlens_test",
            "--max-attempts",
            str(max_attempts),
            "--retry-base-delay-seconds",
            "1",
            "--request-delay-seconds",
            "0",
        ]
    )

    assert exit_code == 0

    # Retrieve the committed operation from the isolated database.
    with case.session_factory() as session:
        operation_id = session.scalars(
            select(HistoricalIngestionOperation.id).where(
                HistoricalIngestionOperation.series_id == case.series_id
            )
        ).one()

    return operation_id


def _execute_operation(operation_id: int) -> int:
    """Execute a registered operation through the real CLI."""

    return cli.main(
        [
            "execute",
            "--operation-id",
            str(operation_id),
            "--expected-database",
            "marketlens_test",
            "--execute",
        ]
    )


def _get_snapshot(
    case: SimpleNamespace,
    operation_id: int,
):
    """Retrieve committed operation progress independently."""

    with case.session_factory() as session:
        repository = HistoricalIngestionProgressRepository(session)

        snapshot = repository.get_snapshot(operation_id)

        assert snapshot is not None

        return snapshot


def _count_candles(case: SimpleNamespace) -> int:
    """Count persisted candles belonging to the test series."""

    with case.session_factory() as session:
        return (
            session.scalar(
                select(func.count(MarketCandle.id)).where(
                    MarketCandle.series_id == case.series_id
                )
            )
            or 0
        )


def _count_imports(case: SimpleNamespace) -> int:
    """Count persisted import attempts belonging to the test series."""

    with case.session_factory() as session:
        return (
            session.scalar(
                select(func.count(MarketDataImport.id)).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
            or 0
        )


def _wait_for_global_lock_release(
    case: SimpleNamespace,
    *,
    timeout_seconds: float = 10,
) -> None:
    """Confirm PostgreSQL releases the terminated executor's lock."""

    coordinator = HistoricalExecutionCoordinator(
        engine=case.engine,
        session_factory=case.session_factory,
    )

    deadline = monotonic() + timeout_seconds

    while True:
        try:
            # Successfully acquiring the lock proves it is available.
            with coordinator.acquire_global_lock():
                return

        except HistoricalDownloaderBusyError:
            # Allow PostgreSQL time to detect the disconnected client.
            if monotonic() >= deadline:
                pytest.fail("Terminated downloader did not release its global lock")

            sleep(0.1)


def test_cli_register_persists_operation_and_windows(
    cli_case: SimpleNamespace,
) -> None:
    """Persist the complete window plan without provider retrieval."""

    case = cli_case

    operation_id = _register_operation(case)
    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.PENDING
    assert snapshot.progress.total_windows == 3
    assert snapshot.progress.pending_windows == 3

    assert snapshot.statistics.received_count == 0
    assert snapshot.statistics.inserted_count == 0

    assert _count_candles(case) == 0
    assert _count_imports(case) == 0

    case.provider.fetch_candles.assert_not_called()


def test_cli_status_reads_persisted_progress(
    cli_case: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Display the persisted state without executing the operation."""

    case = cli_case
    operation_id = _register_operation(case)

    # Discard registration output.
    capsys.readouterr()

    exit_code = cli.main(
        [
            "status",
            "--operation-id",
            str(operation_id),
            "--expected-database",
            "marketlens_test",
        ]
    )

    output = capsys.readouterr().out

    assert exit_code == 0
    assert f"Operation ID:       {operation_id}" in output
    assert "Status:             pending" in output
    assert "Total windows:      3" in output
    assert "Execution progress: 0.00%" in output

    case.provider.fetch_candles.assert_not_called()


def test_cli_list_displays_registered_operation(
    cli_case: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Retrieve recently registered operations without provider access."""

    case = cli_case
    operation_id = _register_operation(case)

    capsys.readouterr()

    exit_code = cli.main(
        [
            "list",
            "--expected-database",
            "marketlens_test",
            "--limit",
            "1",
        ]
    )

    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Operations displayed: 1" in output

    # Verify the displayed row belongs to the registered operation.
    rows = [line.split() for line in output.splitlines() if line.strip()]

    assert [
        str(operation_id),
        str(case.series_id),
        "H1",
        "pending",
        "2026-11-01",
        "2026-11-21",
    ] in rows

    case.provider.fetch_candles.assert_not_called()


def test_cli_executes_registered_operation(
    cli_case: SimpleNamespace,
) -> None:
    """Execute every historical window and persist financial records."""

    case = cli_case
    operation_id = _register_operation(case)

    exit_code = _execute_operation(operation_id)

    assert exit_code == 0

    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.COMPLETED

    assert snapshot.progress.completed_windows == 3
    assert snapshot.progress.remaining_windows == 0

    assert snapshot.statistics.received_count == 3
    assert snapshot.statistics.inserted_count == 3
    assert snapshot.statistics.invalid_count == 0
    assert snapshot.statistics.correction_count == 0

    assert _count_candles(case) == 3
    assert _count_imports(case) == 3

    assert case.provider.fetch_candles.call_count == 3

    # Verify revision history and released execution ownership.
    with case.session_factory() as session:
        candle_ids = select(MarketCandle.id).where(
            MarketCandle.series_id == case.series_id
        )

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.candle_id.in_(candle_ids)
            )
        )

        assert revision_count == 3

        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None


def test_cli_does_not_reexecute_completed_operation(
    cli_case: SimpleNamespace,
) -> None:
    """Return an existing terminal result without duplicate retrieval."""

    case = cli_case
    operation_id = _register_operation(case)

    assert _execute_operation(operation_id) == 0

    first_snapshot = _get_snapshot(case, operation_id)

    case.provider.fetch_candles.reset_mock()

    # Execute the same completed operation again.
    assert _execute_operation(operation_id) == 0

    second_snapshot = _get_snapshot(case, operation_id)

    assert first_snapshot == second_snapshot

    assert _count_candles(case) == 3
    assert _count_imports(case) == 3

    case.provider.fetch_candles.assert_not_called()


def test_cli_returns_partial_exit_code(
    cli_case: SimpleNamespace,
) -> None:
    """Report partial completion when a window returns no candles."""

    case = cli_case
    operation_id = _register_operation(case)

    # Return no candles for every historical window.
    case.provider.fetch_candles.side_effect = None
    case.provider.fetch_candles.return_value = []

    exit_code = _execute_operation(operation_id)

    assert exit_code == 3

    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.PARTIAL
    assert snapshot.progress.partial_windows == 3
    assert snapshot.progress.remaining_windows == 0

    assert _count_candles(case) == 0
    assert _count_imports(case) == 3


def test_cli_returns_failed_exit_code(
    cli_case: SimpleNamespace,
) -> None:
    """Stop execution after a non-retryable historical request failure."""

    case = cli_case
    operation_id = _register_operation(case)

    case.provider.fetch_candles.side_effect = UnsupportedProviderRequestError(
        "Simulated unsupported request"
    )

    exit_code = _execute_operation(operation_id)

    assert exit_code == 1

    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.FAILED
    assert snapshot.progress.failed_windows == 1
    assert snapshot.progress.pending_windows == 2

    assert _count_candles(case) == 0
    assert _count_imports(case) == 1

    assert case.provider.fetch_candles.call_count == 1


def test_cli_resumes_paused_operation(
    cli_case: SimpleNamespace,
) -> None:
    """Resume remaining windows after retry-budget exhaustion."""

    case = cli_case

    # Exhaust the window retry budget after one failed attempt.
    operation_id = _register_operation(
        case,
        max_attempts=1,
    )

    case.provider.fetch_candles.side_effect = ProviderTimeoutError("Simulated timeout")

    assert _execute_operation(operation_id) == 4

    paused = _get_snapshot(case, operation_id)

    assert paused.status == HistoricalOperationStatus.PAUSED
    assert paused.progress.failed_windows == 1
    assert paused.progress.pending_windows == 2

    # Restore provider availability before resuming.
    case.provider.fetch_candles.reset_mock()
    case.provider.fetch_candles.side_effect = _fetch_test_candles

    # The previously failed window remains failed.
    assert _execute_operation(operation_id) == 3

    resumed = _get_snapshot(case, operation_id)

    assert resumed.status == HistoricalOperationStatus.PARTIAL
    assert resumed.progress.completed_windows == 2
    assert resumed.progress.failed_windows == 1
    assert resumed.progress.remaining_windows == 0

    assert _count_candles(case) == 2
    assert _count_imports(case) == 3

    assert case.provider.fetch_candles.call_count == 2


def test_cli_rejects_competing_downloader(
    cli_case: SimpleNamespace,
) -> None:
    """Reject execution while another executor holds the global lock."""

    case = cli_case
    operation_id = _register_operation(case)

    coordinator = HistoricalExecutionCoordinator(
        engine=case.engine,
        session_factory=case.session_factory,
    )

    # Hold the real PostgreSQL advisory lock.
    with coordinator.acquire_global_lock():
        exit_code = _execute_operation(operation_id)

        assert exit_code == 1

    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.PENDING

    assert _count_imports(case) == 0
    assert _count_candles(case) == 0

    case.provider.fetch_candles.assert_not_called()


def test_cli_recovers_expired_running_operation(
    cli_case: SimpleNamespace,
) -> None:
    """Recover an interrupted operation with expired ownership."""

    case = cli_case
    operation_id = _register_operation(case)

    coordinator = HistoricalExecutionCoordinator(
        engine=case.engine,
        session_factory=case.session_factory,
    )

    # Simulate an executor that stops after acquiring ownership.
    with coordinator.acquire_global_lock() as connection:
        coordinator.acquire_operation(
            operation_id=operation_id,
            lock_connection=connection,
        )

    interrupted = _get_snapshot(case, operation_id)

    assert interrupted.status == HistoricalOperationStatus.RUNNING

    # Expire the persisted lease without sleeping.
    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    # Recover the operation through the public CLI.
    assert _execute_operation(operation_id) == 0

    recovered = _get_snapshot(case, operation_id)

    assert recovered.status == HistoricalOperationStatus.COMPLETED
    assert recovered.progress.completed_windows == 3

    assert _count_candles(case) == 3
    assert _count_imports(case) == 3


def test_cli_recovers_without_repeating_committed_windows(
    cli_case: SimpleNamespace,
) -> None:
    """Preserve completed work when recovering interrupted execution."""

    case = cli_case
    operation_id = _register_operation(case)

    def interrupt_second_window(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Simulate interruption during the second provider request."""

        if case.provider.fetch_candles.call_count == 2:
            raise KeyboardInterrupt()

        return _fetch_test_candles(request)

    case.provider.fetch_candles.side_effect = interrupt_second_window

    # Interrupt execution after the first window completes.
    assert _execute_operation(operation_id) == 130

    interrupted = _get_snapshot(case, operation_id)

    assert interrupted.status == HistoricalOperationStatus.RUNNING
    assert interrupted.progress.completed_windows == 1
    assert interrupted.progress.running_windows == 1
    assert interrupted.progress.pending_windows == 1

    assert _count_candles(case) == 1

    first_window_request = case.provider.fetch_candles.call_args_list[0].args[0]

    # Simulate the previous executor's lease expiring.
    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    # Restore normal provider behavior.
    case.provider.fetch_candles.reset_mock()
    case.provider.fetch_candles.side_effect = _fetch_test_candles

    assert _execute_operation(operation_id) == 0

    recovered = _get_snapshot(case, operation_id)

    assert recovered.status == HistoricalOperationStatus.COMPLETED
    assert recovered.progress.completed_windows == 3
    assert recovered.statistics.inserted_count == 3

    assert _count_candles(case) == 3

    # Three successful attempts and one abandoned attempt.
    assert _count_imports(case) == 4

    requests = [call.args[0] for call in case.provider.fetch_candles.call_args_list]

    assert len(requests) == 2

    # The completed first window must not be requested again.
    assert all(
        request.start_time != first_window_request.start_time for request in requests
    )


def test_cli_preserves_cross_table_financial_integrity(
    cli_case: SimpleNamespace,
) -> None:
    """Verify financial values and relationships across persisted tables."""

    case = cli_case

    operation_id = _register_operation(case)

    assert _execute_operation(operation_id) == 0

    snapshot = _get_snapshot(case, operation_id)

    # Retrieve committed financial records independently.
    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.status == "completed"
        assert operation.series_id == case.series_id

        windows = list(
            session.scalars(
                select(HistoricalIngestionWindow)
                .where(HistoricalIngestionWindow.operation_id == operation_id)
                .order_by(HistoricalIngestionWindow.window_number)
            )
        )

        imports = list(
            session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            )
        )

        candles = list(
            session.scalars(
                select(MarketCandle)
                .where(MarketCandle.series_id == case.series_id)
                .order_by(MarketCandle.open_time)
            )
        )

        candle_ids = [candle.id for candle in candles]

        revisions = list(
            session.scalars(
                select(MarketCandleRevision).where(
                    MarketCandleRevision.candle_id.in_(candle_ids)
                )
            )
        )

        # Verify expected record counts.
        assert len(windows) == 3
        assert len(imports) == 3
        assert len(candles) == 3
        assert len(revisions) == 3

        # Build lookup maps for relationship verification.
        windows_by_id = {window.id: window for window in windows}

        imports_by_id = {record.id: record for record in imports}

        revisions_by_candle = {revision.candle_id: revision for revision in revisions}

        # Verify the complete historical window plan.
        assert windows[0].requested_start == (operation.requested_start)

        assert windows[-1].requested_end == (operation.requested_end)

        for previous, current in zip(
            windows,
            windows[1:],
        ):
            assert previous.requested_end == (current.requested_start)

        # Verify each import belongs to the correct window.
        assert {record.window_id for record in imports} == {
            window.id for window in windows
        }

        for record in imports:
            window = windows_by_id[record.window_id]

            assert window.status == "completed"
            assert record.status == "completed"

            assert record.requested_start == (window.requested_start)

            assert record.requested_end == (window.requested_end)

            assert record.timeframe == operation.timeframe
            assert record.series_id == operation.series_id

            assert record.attempt_number == 1
            assert record.received_count == 1
            assert record.inserted_count == 1
            assert record.duplicate_count == 0
            assert record.correction_count == 0
            assert record.invalid_count == 0

        # Verify unique candle identities.
        identities = {
            (
                candle.series_id,
                candle.timeframe,
                candle.open_time,
            )
            for candle in candles
        }

        assert len(identities) == len(candles)

        # Verify financial values and revision provenance.
        for candle in candles:
            revision = revisions_by_candle[candle.id]
            record = imports_by_id[revision.import_id]

            assert candle.series_id == record.series_id
            assert candle.timeframe == record.timeframe

            assert record.requested_start <= candle.open_time < record.requested_end

            assert record.last_committed_open_time == (candle.open_time)

            assert candle.current_revision_number == 1
            assert revision.revision_number == 1
            assert revision.reason == "initial_import"

            # Verify canonical values against the original response.
            assert candle.open == Decimal("3900.00")
            assert candle.high == Decimal("3910.00")
            assert candle.low == Decimal("3890.00")
            assert candle.close == Decimal("3905.00")
            assert candle.volume == Decimal("10.00")
            assert candle.is_complete is True

            # Verify canonical values match their revision.
            assert candle.open == revision.open
            assert candle.high == revision.high
            assert candle.low == revision.low
            assert candle.close == revision.close
            assert candle.volume == revision.volume
            assert candle.is_complete == revision.is_complete

        # Verify reported statistics match committed records.
        assert snapshot.statistics.inserted_count == sum(
            record.inserted_count for record in imports
        )

        assert snapshot.statistics.received_count == sum(
            record.received_count for record in imports
        )

        assert snapshot.statistics.inserted_count == len(revisions)

        assert snapshot.progress.completed_windows == len(windows)

        # Each successful import must own one initial revision.
        assert {revision.import_id for revision in revisions} == {
            record.id for record in imports
        }


def test_cli_recovers_after_actual_process_termination(
    cli_case: SimpleNamespace,
) -> None:
    """Recover committed financial work after forced process termination."""

    case = cli_case

    operation_id = _register_operation(case)

    # Explicitly use Windows-compatible multiprocessing behavior.
    context = get_context("spawn")

    second_window_started = context.Event()

    process = context.Process(
        target=_run_interruptible_downloader,
        args=(
            case.engine.url,
            operation_id,
            case.series_id,
            case.provider.provider_code,
            second_window_started,
        ),
        name="historical-downloader-crash-test",
    )

    process.start()

    try:
        # Wait until the child reaches its second provider request.
        assert second_window_started.wait(timeout=60), (
            "Child process did not reach the expected interruption point"
        )

        assert process.is_alive()

        # Verify the first window is committed before terminating.
        before_crash = _get_snapshot(case, operation_id)

        assert before_crash.status == HistoricalOperationStatus.RUNNING
        assert before_crash.progress.completed_windows == 1
        assert before_crash.progress.running_windows == 1
        assert before_crash.progress.pending_windows == 1

        assert _count_candles(case) == 1
        assert _count_imports(case) == 2

        # Verify the child actually holds the global downloader lock.
        coordinator = HistoricalExecutionCoordinator(
            engine=case.engine,
            session_factory=case.session_factory,
        )

        with pytest.raises(HistoricalDownloaderBusyError):
            with coordinator.acquire_global_lock():
                pytest.fail("Child process did not hold the global lock")

        # Capture committed financial data and execution ownership.
        with case.session_factory() as session:
            candle = session.scalars(
                select(MarketCandle).where(MarketCandle.series_id == case.series_id)
            ).one()

            original_candle_id = candle.id
            original_open_time = candle.open_time

            original_values = (
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                candle.volume,
                candle.is_complete,
            )

            revision = session.scalars(
                select(MarketCandleRevision).where(
                    MarketCandleRevision.candle_id == candle.id
                )
            ).one()

            original_revision_id = revision.id

            operation = session.get(
                HistoricalIngestionOperation,
                operation_id,
            )

            assert operation is not None

            original_token = operation.execution_token

            assert original_token is not None

        # Force termination without graceful Python cleanup.
        process.terminate()
        process.join(timeout=10)

        assert not process.is_alive()
        assert process.exitcode is not None
        assert process.exitcode != 0

    finally:
        # Ensure a failed assertion cannot leave the child running.
        if process.is_alive():
            process.kill()
            process.join(timeout=10)

        if process.is_alive():
            pytest.fail("Could not stop the isolated child process")

        process.close()

    # Confirm PostgreSQL released the dead process's global lock.
    _wait_for_global_lock_release(case)

    # The persisted operation must remain recoverable.
    interrupted = _get_snapshot(case, operation_id)

    assert interrupted.status == HistoricalOperationStatus.RUNNING
    assert interrupted.progress.completed_windows == 1
    assert interrupted.progress.running_windows == 1
    assert interrupted.progress.pending_windows == 1

    assert _count_candles(case) == 1
    assert _count_imports(case) == 2

    with case.session_factory.begin() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token == original_token

        # Confirm the previous attempt was interrupted during retrieval.
        abandoned_import = session.scalars(
            select(MarketDataImport).where(
                MarketDataImport.series_id == case.series_id,
                MarketDataImport.status == "running",
            )
        ).one()

        abandoned_import_id = abandoned_import.id

        assert abandoned_import.inserted_count == 0
        assert abandoned_import.last_committed_open_time is None

        # Simulate lease expiration without waiting two minutes.
        operation.lease_expires_at = session.scalar(
            text("SELECT clock_timestamp() - INTERVAL '1 second'")
        )

    # Recover through the normal public CLI.
    assert _execute_operation(operation_id) == 0

    recovered = _get_snapshot(case, operation_id)

    assert recovered.status == HistoricalOperationStatus.COMPLETED
    assert recovered.progress.completed_windows == 3
    assert recovered.progress.remaining_windows == 0

    assert recovered.statistics.inserted_count == 3
    assert recovered.statistics.correction_count == 0
    assert recovered.statistics.duplicate_count == 0

    assert _count_candles(case) == 3
    assert _count_imports(case) == 4

    # Only the two unfinished windows should be downloaded.
    assert case.provider.fetch_candles.call_count == 2

    requests = [call.args[0] for call in case.provider.fetch_candles.call_args_list]

    assert all(request.start_time != original_open_time for request in requests)

    # Independently verify preserved financial records.
    with case.session_factory() as session:
        candle = session.get(
            MarketCandle,
            original_candle_id,
        )

        assert candle is not None

        assert (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume,
            candle.is_complete,
        ) == original_values

        assert candle.open_time == original_open_time
        assert candle.current_revision_number == 1

        revision = session.get(
            MarketCandleRevision,
            original_revision_id,
        )

        assert revision is not None
        assert revision.candle_id == original_candle_id
        assert revision.revision_number == 1

        # Verify the abandoned attempt has a durable failure record.
        abandoned_import = session.get(
            MarketDataImport,
            abandoned_import_id,
        )

        assert abandoned_import is not None
        assert abandoned_import.status == "failed"

        assert abandoned_import.failure_code == ("execution_abandoned")

        assert abandoned_import.inserted_count == 0

        # An abandoned import must not own any financial revisions.
        abandoned_revisions = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.import_id == abandoned_import_id
            )
        )

        assert abandoned_revisions == 0

        # Verify final ownership was released.
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None
        assert operation.execution_token is None
        assert operation.lease_expires_at is None
        assert operation.finished_at is not None


@pytest.mark.skipif(
    os.getenv("MARKETLENS_RUN_WORKLOAD_TESTS") != "1",
    reason="Historical workload tests are opt-in",
)
def test_cli_handles_dense_m1_workload(
    cli_case: SimpleNamespace,
) -> None:
    """Measure persistence of a maximum-density seven-day M1 batch."""

    case = cli_case

    expected_candles = 10_080

    # Register one complete seven-day M1 window.
    operation_id = _register_operation(
        case,
        timeframe="M1",
        start="2026-11-01",
        end="2026-11-08",
    )

    case.provider.fetch_candles.side_effect = _fetch_dense_m1_candles

    # Measure the full execution duration.
    started_at = perf_counter()

    exit_code = _execute_operation(operation_id)

    elapsed_seconds = perf_counter() - started_at

    # Confirm successful historical execution.
    assert exit_code == 0

    snapshot = _get_snapshot(case, operation_id)

    assert snapshot.status == HistoricalOperationStatus.COMPLETED
    assert snapshot.progress.total_windows == 1
    assert snapshot.progress.completed_windows == 1

    assert snapshot.statistics.received_count == expected_candles
    assert snapshot.statistics.inserted_count == expected_candles
    assert snapshot.statistics.duplicate_count == 0
    assert snapshot.statistics.correction_count == 0
    assert snapshot.statistics.invalid_count == 0

    assert _count_candles(case) == expected_candles
    assert _count_imports(case) == 1

    case.provider.fetch_candles.assert_called_once()

    # Independently verify committed financial records.
    with case.session_factory() as session:
        candles = list(
            session.scalars(
                select(MarketCandle)
                .where(MarketCandle.series_id == case.series_id)
                .order_by(MarketCandle.open_time)
            )
        )

        assert len(candles) == expected_candles

        # Verify that no timestamps were lost or duplicated.
        request = case.provider.fetch_candles.call_args.args[0]

        for index, candle in enumerate(candles):
            assert candle.open_time == (request.start_time + timedelta(minutes=index))

            assert candle.current_revision_number == 1
            assert candle.timeframe == "M1"
            assert candle.is_complete is True

        candle_ids = select(MarketCandle.id).where(
            MarketCandle.series_id == case.series_id
        )

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.candle_id.in_(candle_ids)
            )
        )

        assert revision_count == expected_candles

        import_record = session.scalars(
            select(MarketDataImport).where(MarketDataImport.series_id == case.series_id)
        ).one()

        assert import_record.status == "completed"

        assert import_record.last_committed_open_time == (candles[-1].open_time)

    # Report throughput without imposing an arbitrary time threshold.
    candles_per_second = expected_candles / elapsed_seconds

    print("\nDense M1 workload benchmark")
    print("-" * 50)
    print(f"Persisted candles:  {expected_candles:,}")
    print(f"Persisted revisions: {revision_count:,}")
    print(f"Execution duration: {elapsed_seconds:.2f} seconds")
    print(f"Throughput:         {candles_per_second:.2f} candles/sec")


@pytest.mark.skipif(
    os.getenv("MARKETLENS_RUN_WORKLOAD_TESTS") != "1",
    reason="Historical workload tests are opt-in",
)
def test_cli_handles_ten_year_orchestration(
    cli_case: SimpleNamespace,
) -> None:
    """Verify execution and progress across a ten-year historical plan."""

    case = cli_case

    expected_windows = 522

    # Register ten years of historical data.
    registration_started_at = perf_counter()

    operation_id = _register_operation(
        case,
        timeframe="H1",
        start="2016-12-01",
        end="2026-12-01",
    )

    registration_seconds = perf_counter() - registration_started_at

    initial = _get_snapshot(case, operation_id)

    assert initial.status == HistoricalOperationStatus.PENDING
    assert initial.progress.total_windows == expected_windows
    assert initial.progress.pending_windows == expected_windows

    case.provider.fetch_candles.assert_not_called()

    # Use one deterministic candle per window to isolate orchestration.
    case.provider.fetch_candles.side_effect = _fetch_test_candles

    execution_started_at = perf_counter()

    exit_code = _execute_operation(operation_id)

    execution_seconds = perf_counter() - execution_started_at

    assert exit_code == 0

    completed = _get_snapshot(case, operation_id)

    assert completed.status == HistoricalOperationStatus.COMPLETED

    assert completed.progress.total_windows == expected_windows
    assert completed.progress.completed_windows == expected_windows
    assert completed.progress.remaining_windows == 0
    assert completed.progress.failed_windows == 0

    assert completed.statistics.inserted_count == expected_windows
    assert completed.statistics.duplicate_count == 0
    assert completed.statistics.correction_count == 0

    assert _count_candles(case) == expected_windows
    assert _count_imports(case) == expected_windows

    assert case.provider.fetch_candles.call_count == expected_windows

    # Verify chronological and contiguous provider requests.
    requests = [call.args[0] for call in case.provider.fetch_candles.call_args_list]

    for previous, current in zip(requests, requests[1:]):
        assert previous.end_time == current.start_time

    # Verify the execution preserved the complete requested range.
    with case.session_factory() as session:
        operation = session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

        assert operation is not None

        assert requests[0].start_time == operation.requested_start
        assert requests[-1].end_time == operation.requested_end

        assert operation.execution_token is None
        assert operation.lease_expires_at is None

        candle_ids = select(MarketCandle.id).where(
            MarketCandle.series_id == case.series_id
        )

        revision_count = session.scalar(
            select(func.count(MarketCandleRevision.id)).where(
                MarketCandleRevision.candle_id.in_(candle_ids)
            )
        )

        assert revision_count == expected_windows

    # Confirm terminal execution remains idempotent at this scale.
    case.provider.fetch_candles.reset_mock()

    assert _execute_operation(operation_id) == 0

    case.provider.fetch_candles.assert_not_called()

    assert _get_snapshot(case, operation_id) == completed
    assert _count_imports(case) == expected_windows
    assert _count_candles(case) == expected_windows

    # Report registration and orchestration performance.
    print("\nTen-year orchestration benchmark")
    print("-" * 50)
    print(f"Historical windows:    {expected_windows}")
    print(f"Registration duration: {registration_seconds:.2f} seconds")
    print(f"Execution duration:    {execution_seconds:.2f} seconds")
    print(f"Average window time:   {execution_seconds / expected_windows:.4f} seconds")
    print(f"Windows per second:    {expected_windows / execution_seconds:.2f}")
