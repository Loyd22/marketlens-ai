from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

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
    ImportFinalizationError,
    ImportLifecycleError,
    InstrumentNotFoundError,
    InvalidProviderResponseError,
    ProviderConnectionError,
    ProviderTimeoutError,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionRequest,
    IngestionResult,
)
from app.market_data.provider import MarketDataProvider
from app.models import (
    Instrument,
    MarketCandle,
    MarketCandleRevision,
    MarketDataImport,
    MarketDataSeries,
    MarketDataSource,
)
from app.repositories.market_data_import_repository import (
    MarketDataImportRepository,
)
from app.services.market_candle_write_service import (
    CandleInput,
    HistoricalCorrectionRequiredError,
)
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)

# ============================================================
# Integration test fixture
# ============================================================


@pytest.fixture
def ingestion_case(
    test_engine: Engine,
) -> Iterator[SimpleNamespace]:
    """Create committed market data identities for ingestion tests."""

    # Generate unique identities to isolate each test.
    suffix = uuid4().hex[:10]
    symbol = f"T/{suffix}"
    provider_code = f"ingestion_{suffix}"

    # Connect exclusively to the existing test database.
    session_factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    start = datetime(2026, 11, 16, tzinfo=timezone.utc)

    market_request = MarketDataRequest(
        instrument=symbol,
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=start,
        end_time=start + timedelta(days=1),
    )

    request = IngestionRequest(
        market_request=market_request,
    )

    # Mock external retrieval while using actual PostgreSQL.
    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = provider_code

    service = MarketDataIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    # Commit parent records for visibility across sessions.
    with session_factory.begin() as session:
        instrument = Instrument(
            symbol=symbol,
            base_currency="XAU",
            quote_currency="USD",
            display_name="Ingestion Test Gold",
        )

        source = MarketDataSource(
            code=provider_code,
            name="Ingestion Test Provider",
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
        yield SimpleNamespace(
            service=service,
            request=request,
            provider=provider,
            session_factory=session_factory,
            instrument_id=instrument_id,
            source_id=source_id,
            series_id=series_id,
        )

    finally:
        # Remove only records associated with the current test.
        with session_factory.begin() as session:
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

            session.execute(
                delete(MarketDataSeries).where(MarketDataSeries.id == series_id)
            )

            session.execute(
                delete(MarketDataSource).where(MarketDataSource.id == source_id)
            )

            session.execute(delete(Instrument).where(Instrument.id == instrument_id))


# ============================================================
# Import initialization transaction tests
# ============================================================


def test_initialize_import_commits_running_record(
    ingestion_case: SimpleNamespace,
) -> None:
    """Verify that initialization commits a visible running import."""

    case = ingestion_case

    import_id, series_id = case.service._initialize_import(case.request)

    assert series_id == case.series_id

    # Read the committed import through an independent session.
    with case.session_factory() as session:
        repository = MarketDataImportRepository(session)

        record = repository.get_by_id(import_id)

        assert record is not None
        assert record.id == import_id
        assert record.series_id == series_id

        assert record.status == "running"
        assert record.timeframe == "H1"

        assert record.requested_start == case.request.market_request.start_time

        assert record.requested_end == case.request.market_request.end_time

        # Verify lifecycle timestamps.
        assert record.started_at is not None
        assert record.heartbeat_at == record.started_at
        assert record.updated_at == record.started_at
        assert record.finished_at is None
        assert record.error_message is None

        # No candles have been retrieved or processed yet.
        assert record.attempt_count == 1
        assert record.received_count == 0
        assert record.inserted_count == 0
        assert record.duplicate_count == 0
        assert record.invalid_count == 0
        assert record.correction_count == 0
        assert record.last_committed_open_time is None

    case.provider.fetch_candles.assert_not_called()


def test_initialize_import_rolls_back_after_transition_failure(
    ingestion_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Roll back initialization when execution fails before commit."""

    case = ingestion_case

    original_mark_running = MarketDataImportRepository.mark_running

    def fail_after_transition(
        repository: MarketDataImportRepository,
        record: MarketDataImport,
    ) -> None:
        """Simulate a failure after flushing the running transition."""

        # Execute the real repository operation first.
        original_mark_running(repository, record)

        assert record.id is not None
        assert record.status == "running"

        # Interrupt execution before transaction commit.
        raise RuntimeError("Simulated initialization failure")

    monkeypatch.setattr(
        MarketDataImportRepository,
        "mark_running",
        fail_after_transition,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated initialization failure",
    ):
        case.service._initialize_import(case.request)

    # Verify that no import survived the rollback.
    with case.session_factory() as session:
        records = session.scalars(
            select(MarketDataImport).where(MarketDataImport.series_id == case.series_id)
        ).all()

        assert len(records) == 0

        # Previously committed parent records remain intact.
        assert (
            session.get(
                MarketDataSeries,
                case.series_id,
            )
            is not None
        )

    case.provider.fetch_candles.assert_not_called()


def test_initialize_import_rejects_unknown_identity(
    ingestion_case: SimpleNamespace,
) -> None:
    """Reject an unregistered instrument without creating an import."""

    case = ingestion_case

    market_request = case.request.market_request

    unknown_request = IngestionRequest(
        market_request=MarketDataRequest(
            instrument=f"U/{uuid4().hex[:10]}",
            feed_code=market_request.feed_code,
            timeframe=market_request.timeframe,
            quote_type=market_request.quote_type,
            start_time=market_request.start_time,
            end_time=market_request.end_time,
        )
    )

    with pytest.raises(InstrumentNotFoundError):
        case.service._initialize_import(unknown_request)

    # Verify that identity resolution did not create an import.
    with case.session_factory() as session:
        records = session.scalars(
            select(MarketDataImport).where(MarketDataImport.series_id == case.series_id)
        ).all()

        assert len(records) == 0

    case.provider.fetch_candles.assert_not_called()


# ============================================================
# Stale ORM state protection
# ============================================================


def test_stale_session_cannot_overwrite_completed_import(
    ingestion_case: SimpleNamespace,
) -> None:
    """Reject a stale failure transition after another session completes."""

    case = ingestion_case

    import_id, _ = case.service._initialize_import(case.request)

    # Session B loads the initial running status.
    with case.session_factory() as stale_session:
        stale_repository = MarketDataImportRepository(stale_session)

        stale_record = stale_repository.get_by_id(import_id)

        assert stale_record is not None
        assert stale_record.status == "running"

        # Session A independently completes the import.
        with case.session_factory.begin() as active_session:
            active_repository = MarketDataImportRepository(active_session)

            active_record = active_repository.get_by_id(import_id)

            assert active_record is not None

            active_repository.mark_completed(active_record)

        # Session B still contains its previously loaded state.
        assert stale_record.status == "running"

        # Refreshing the row must reject the stale transition.
        with pytest.raises(
            ValueError,
            match="Only active imports",
        ):
            stale_repository.mark_failed(
                stale_record,
                error_message="Stale failure attempt",
            )

        assert stale_record.status == "completed"

        # Release the row lock acquired by the rejected operation.
        stale_session.rollback()

    # Independently verify the final committed state.
    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            import_id,
        )

        assert record is not None
        assert record.status == "completed"
        assert record.error_message is None
        assert record.finished_at is not None


# ============================================================
# Concurrent lifecycle transition verification
# ============================================================


def _run_concurrent_finalization(
    session_factory: sessionmaker[Session],
    barrier: Barrier,
    import_id: int,
    target_status: str,
) -> str:
    """Attempt a terminal transition using an independent session."""

    try:
        with session_factory.begin() as session:
            # Limit database waits during concurrency testing.
            session.execute(text("SET LOCAL lock_timeout = '5s'"))

            session.execute(text("SET LOCAL statement_timeout = '10s'"))

            repository = MarketDataImportRepository(session)

            record = repository.get_by_id(import_id)

            assert record is not None
            assert record.status == "running"

            # Ensure both threads initially observe running state.
            barrier.wait(timeout=10)

            if target_status == "completed":
                repository.mark_completed(record)

            elif target_status == "failed":
                repository.mark_failed(
                    record,
                    error_message="Concurrent failure attempt",
                )

            else:
                raise AssertionError(f"Unexpected target status: {target_status}")

        # Return success only after transaction commit.
        return target_status

    except ValueError as exc:
        # Accept only the expected lifecycle rejection.
        expected_message = (
            "Only running imports can be completed"
            if target_status == "completed"
            else "Only active imports can be marked as failed"
        )

        if str(exc) != expected_message:
            raise

        return "rejected"


def test_concurrent_finalization_allows_only_one_transition(
    ingestion_case: SimpleNamespace,
) -> None:
    """Allow only one competing terminal transition to commit."""

    case = ingestion_case

    import_id, _ = case.service._initialize_import(case.request)

    # Synchronize the two competing execution threads.
    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                _run_concurrent_finalization,
                case.session_factory,
                barrier,
                import_id,
                target_status,
            )
            for target_status in ("completed", "failed")
        ]

        outcomes = [future.result(timeout=20) for future in futures]

    # Exactly one competing transition must be rejected.
    assert outcomes.count("rejected") == 1

    successful_outcomes = [outcome for outcome in outcomes if outcome != "rejected"]

    assert len(successful_outcomes) == 1

    winner = successful_outcomes[0]

    assert winner in ("completed", "failed")

    # Verify that PostgreSQL contains the winning terminal state.
    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            import_id,
        )

        assert record is not None
        assert record.status == winner
        assert record.finished_at is not None

        assert record.updated_at == record.finished_at
        assert record.heartbeat_at == record.finished_at

        if winner == "completed":
            assert record.error_message is None

        else:
            assert record.error_message == "Concurrent failure attempt"


# ============================================================
# Phase 4.6.6.4 — Transaction rollback and integrity testing
# ============================================================


@pytest.fixture
def normalized_batch(
    ingestion_case: SimpleNamespace,
) -> list[CandleInput]:
    """Create three valid normalized historical candles."""

    case = ingestion_case
    start = case.request.market_request.start_time

    # Create deterministic synthetic market data.
    provider_candles = [
        ProviderCandle(
            open_time=start + timedelta(hours=hour),
            open=Decimal("3900.00") + Decimal(hour),
            high=Decimal("3910.00") + Decimal(hour),
            low=Decimal("3890.00") + Decimal(hour),
            close=Decimal("3905.00") + Decimal(hour),
            volume=Decimal("10.50"),
            is_complete=True,
        )
        for hour in range(3)
    ]

    # Reuse the actual production normalization logic.
    return case.service._normalize_batch(
        provider_candles,
        series_id=case.series_id,
        timeframe=Timeframe.H1,
    )


def _persist_new_import(
    case: SimpleNamespace,
    candles: list[CandleInput],
    *,
    accept_correction: bool = False,
) -> IngestionResult:
    """Initialize and persist a new import using real transactions."""

    request = replace(
        case.request,
        accept_correction=accept_correction,
    )

    import_id, series_id = case.service._initialize_import(request)

    return case.service._persist_batch(
        candles,
        import_id=import_id,
        series_id=series_id,
        request=request,
    )


def _read_persistence_state(
    case: SimpleNamespace,
    import_id: int,
) -> SimpleNamespace:
    """Read committed database state through an independent session."""

    with case.session_factory() as session:
        record = session.get(
            MarketDataImport,
            import_id,
        )

        assert record is not None

        # Retrieve candles associated with this test's series.
        candles = session.scalars(
            select(MarketCandle)
            .where(MarketCandle.series_id == case.series_id)
            .order_by(MarketCandle.open_time)
        ).all()

        # Retrieve the complete revision history.
        revisions = session.scalars(
            select(MarketCandleRevision)
            .join(
                MarketCandle,
                MarketCandle.id == MarketCandleRevision.candle_id,
            )
            .where(MarketCandle.series_id == case.series_id)
            .order_by(
                MarketCandleRevision.candle_id,
                MarketCandleRevision.revision_number,
            )
        ).all()

        return SimpleNamespace(
            record=record,
            candles=candles,
            revisions=revisions,
        )


def _assert_unprocessed_import(
    record: MarketDataImport,
) -> None:
    """Verify that no processing metadata survived a rollback."""

    assert record.status == "running"

    assert record.received_count == 0
    assert record.inserted_count == 0
    assert record.duplicate_count == 0
    assert record.correction_count == 0
    assert record.invalid_count == 0

    assert record.last_committed_open_time is None
    assert record.finished_at is None
    assert record.error_message is None


def test_persist_batch_commits_candles_and_revisions(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Commit all candles, revisions and import metadata."""

    case = ingestion_case

    result = _persist_new_import(
        case,
        normalized_batch,
    )

    assert result.status == ImportStatus.COMPLETED
    assert result.received_count == 3
    assert result.inserted_count == 3
    assert result.duplicate_count == 0
    assert result.correction_count == 0

    # Verify committed state using another session.
    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    for stored, expected in zip(
        state.candles,
        normalized_batch,
        strict=True,
    ):
        assert stored.series_id == case.series_id
        assert stored.timeframe == "H1"
        assert stored.open_time == expected.open_time

        assert stored.open == expected.open
        assert stored.high == expected.high
        assert stored.low == expected.low
        assert stored.close == expected.close
        assert stored.volume == expected.volume
        assert stored.is_complete == expected.is_complete

        assert stored.current_revision_number == 1

    for revision in state.revisions:
        assert revision.revision_number == 1
        assert revision.import_id == result.import_id
        assert revision.reason == "initial_import"

    record = state.record

    assert record.status == "completed"
    assert record.received_count == 3
    assert record.inserted_count == 3
    assert record.duplicate_count == 0
    assert record.correction_count == 0
    assert record.invalid_count == 0

    assert record.last_committed_open_time == normalized_batch[-1].open_time

    assert record.finished_at is not None
    assert record.updated_at == record.finished_at
    assert record.heartbeat_at == record.finished_at
    assert record.error_message is None

    case.provider.fetch_candles.assert_not_called()


def test_persist_batch_reimport_does_not_duplicate_records(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Reimport identical candles without creating duplicate records."""

    case = ingestion_case

    first = _persist_new_import(
        case,
        normalized_batch,
    )

    second = _persist_new_import(
        case,
        normalized_batch,
    )

    assert first.import_id != second.import_id

    assert second.status == ImportStatus.COMPLETED
    assert second.received_count == 3
    assert second.inserted_count == 0
    assert second.duplicate_count == 3
    assert second.correction_count == 0

    state = _read_persistence_state(
        case,
        second.import_id,
    )

    # No new candles or revisions should be created.
    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    assert all(candle.current_revision_number == 1 for candle in state.candles)

    # Preserve provenance from the original import.
    assert all(revision.import_id == first.import_id for revision in state.revisions)

    assert state.record.status == "completed"
    assert state.record.inserted_count == 0
    assert state.record.duplicate_count == 3

    assert state.record.last_committed_open_time == normalized_batch[-1].open_time


def test_persist_batch_preserves_accepted_correction_history(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Accept an authorized correction and preserve previous revisions."""

    case = ingestion_case

    first = _persist_new_import(
        case,
        normalized_batch,
    )

    original = normalized_batch[1]

    corrected = replace(
        original,
        close=original.close + Decimal("1.00"),
    )

    corrected_batch = [
        normalized_batch[0],
        corrected,
        normalized_batch[2],
    ]

    second = _persist_new_import(
        case,
        corrected_batch,
        accept_correction=True,
    )

    assert second.status == ImportStatus.COMPLETED
    assert second.inserted_count == 0
    assert second.duplicate_count == 2
    assert second.correction_count == 1

    state = _read_persistence_state(
        case,
        second.import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 4

    stored = state.candles[1]

    assert stored.close == corrected.close
    assert stored.current_revision_number == 2

    revisions = [
        revision for revision in state.revisions if revision.candle_id == stored.id
    ]

    assert len(revisions) == 2

    # Preserve the originally accepted candle.
    assert revisions[0].revision_number == 1
    assert revisions[0].close == original.close
    assert revisions[0].import_id == first.import_id
    assert revisions[0].reason == "initial_import"

    # Record the newly accepted historical correction.
    assert revisions[1].revision_number == 2
    assert revisions[1].close == corrected.close
    assert revisions[1].import_id == second.import_id
    assert revisions[1].reason == "accepted_correction"

    assert state.record.correction_count == 1
    assert state.record.duplicate_count == 2
    assert state.record.status == "completed"


def test_persist_batch_rolls_back_unauthorized_correction(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Roll back earlier inserts when a historical correction is rejected."""

    case = ingestion_case

    existing = normalized_batch[1]

    first = _persist_new_import(
        case,
        [existing],
    )

    corrected = replace(
        existing,
        close=existing.close + Decimal("1.00"),
    )

    incoming = [
        normalized_batch[0],
        corrected,
        normalized_batch[2],
    ]

    import_id, series_id = case.service._initialize_import(case.request)

    with pytest.raises(HistoricalCorrectionRequiredError):
        case.service._persist_batch(
            incoming,
            import_id=import_id,
            series_id=series_id,
            request=case.request,
        )

    state = _read_persistence_state(
        case,
        import_id,
    )

    # Only the previously committed candle may remain.
    assert len(state.candles) == 1
    assert len(state.revisions) == 1

    stored = state.candles[0]

    assert stored.open_time == existing.open_time
    assert stored.close == existing.close
    assert stored.current_revision_number == 1

    assert state.revisions[0].import_id == first.import_id
    assert state.revisions[0].close == existing.close

    # The failed batch must not retain processing metadata.
    _assert_unprocessed_import(state.record)


def test_persist_batch_commits_empty_import_as_partial(
    ingestion_case: SimpleNamespace,
) -> None:
    """Persist an empty import without claiming historical coverage."""

    case = ingestion_case

    result = _persist_new_import(
        case,
        [],
    )

    assert result.status == ImportStatus.PARTIAL
    assert result.received_count == 0
    assert result.processed_count == 0
    assert result.last_committed_open_time is None
    assert result.error_message is not None

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    record = state.record

    assert record.status == "partial"
    assert record.received_count == 0
    assert record.inserted_count == 0
    assert record.duplicate_count == 0
    assert record.correction_count == 0
    assert record.invalid_count == 0

    assert record.finished_at is not None
    assert record.last_committed_open_time is None
    assert record.error_message == result.error_message


def test_persist_batch_checkpoints_latest_processed_candle(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Record the latest processed timestamp without claiming continuity."""

    case = ingestion_case

    # Deliberately omit the middle candle.
    candles = [
        normalized_batch[0],
        normalized_batch[2],
    ]

    result = _persist_new_import(
        case,
        candles,
    )

    assert result.status == ImportStatus.COMPLETED
    assert result.received_count == 2
    assert result.inserted_count == 2

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 2
    assert len(state.revisions) == 2

    assert [candle.open_time for candle in state.candles] == [
        normalized_batch[0].open_time,
        normalized_batch[2].open_time,
    ]

    assert state.record.last_committed_open_time == normalized_batch[2].open_time


@pytest.mark.parametrize(
    "failure_stage",
    ["checkpoint", "finalization"],
)
def test_persist_batch_rolls_back_after_metadata_failure(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
    failure_stage: str,
) -> None:
    """Roll back candle writes and metadata when finalization fails."""

    case = ingestion_case

    import_id, series_id = case.service._initialize_import(case.request)

    original_checkpoint = MarketDataImportRepository.record_checkpoint

    original_completed = MarketDataImportRepository.mark_completed

    def fail_after_checkpoint(
        repository: MarketDataImportRepository,
        record: MarketDataImport,
        *,
        last_committed_open_time: datetime,
    ) -> None:
        """Fail after the actual checkpoint operation has flushed."""

        original_checkpoint(
            repository,
            record,
            last_committed_open_time=(last_committed_open_time),
        )

        assert record.inserted_count == 3

        assert record.last_committed_open_time == normalized_batch[-1].open_time

        raise RuntimeError("Simulated checkpoint failure")

    def fail_after_finalization(
        repository: MarketDataImportRepository,
        record: MarketDataImport,
    ) -> None:
        """Fail after the completed transition has flushed."""

        original_completed(
            repository,
            record,
        )

        assert record.status == "completed"
        assert record.inserted_count == 3
        assert record.finished_at is not None

        raise RuntimeError("Simulated finalization failure")

    # Inject failure after a real database operation.
    if failure_stage == "checkpoint":
        monkeypatch.setattr(
            MarketDataImportRepository,
            "record_checkpoint",
            fail_after_checkpoint,
        )

    else:
        monkeypatch.setattr(
            MarketDataImportRepository,
            "mark_completed",
            fail_after_finalization,
        )

    with pytest.raises(
        RuntimeError,
        match=f"Simulated {failure_stage} failure",
    ):
        case.service._persist_batch(
            normalized_batch,
            import_id=import_id,
            series_id=series_id,
            request=case.request,
        )

    state = _read_persistence_state(
        case,
        import_id,
    )

    # All financial changes must have been rolled back.
    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    # Counters, checkpoint and terminal status must also roll back.
    _assert_unprocessed_import(state.record)


def test_persist_batch_rejects_completed_import_reprocessing(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Prevent a completed import from processing another batch."""

    case = ingestion_case

    result = _persist_new_import(
        case,
        normalized_batch,
    )

    before = _read_persistence_state(
        case,
        result.import_id,
    )

    with pytest.raises(
        ImportLifecycleError,
        match="Only running imports",
    ):
        case.service._persist_batch(
            normalized_batch,
            import_id=result.import_id,
            series_id=case.series_id,
            request=case.request,
        )

    after = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(after.candles) == 3
    assert len(after.revisions) == 3

    assert after.record.status == "completed"
    assert after.record.received_count == 3
    assert after.record.inserted_count == 3
    assert after.record.duplicate_count == 0

    assert after.record.finished_at == before.record.finished_at

    assert (
        after.record.last_committed_open_time == before.record.last_committed_open_time
    )


def test_concurrent_persistence_allows_only_one_batch(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow only one competing persistence transaction to succeed."""

    case = ingestion_case

    import_id, series_id = case.service._initialize_import(case.request)

    barrier = Barrier(2)

    original_lock = MarketDataImportRepository.get_by_id_for_update

    def synchronized_lock(
        repository: MarketDataImportRepository,
        target_import_id: int,
    ) -> MarketDataImport | None:
        """Synchronize both transactions before acquiring the row lock."""

        # Bound database waits during the concurrency test.
        repository.session.execute(text("SET LOCAL lock_timeout = '5s'"))

        repository.session.execute(text("SET LOCAL statement_timeout = '10s'"))

        # Both workers must reach this point before either locks the row.
        barrier.wait(timeout=10)

        return original_lock(
            repository,
            target_import_id,
        )

    monkeypatch.setattr(
        MarketDataImportRepository,
        "get_by_id_for_update",
        synchronized_lock,
    )

    def persist() -> str:
        """Attempt batch persistence through an independent transaction."""

        try:
            result = case.service._persist_batch(
                normalized_batch,
                import_id=import_id,
                series_id=series_id,
                request=case.request,
            )

            assert result.status == ImportStatus.COMPLETED
            assert result.inserted_count == 3

            return "completed"

        except ImportLifecycleError as exc:
            # Accept only the expected lifecycle rejection.
            if str(exc) != ("Only running imports can persist candles"):
                raise

            return "rejected"

    # Execute two competing persistence operations.
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(persist) for _ in range(2)]

        outcomes = [future.result(timeout=20) for future in futures]

    assert sorted(outcomes) == [
        "completed",
        "rejected",
    ]

    state = _read_persistence_state(
        case,
        import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    assert state.record.status == "completed"
    assert state.record.received_count == 3
    assert state.record.inserted_count == 3
    assert state.record.duplicate_count == 0
    assert state.record.correction_count == 0

    assert state.record.last_committed_open_time == normalized_batch[-1].open_time


# ============================================================
# Phase 4.6.7.4.4 — PostgreSQL reconciliation integration tests
# ============================================================


def _as_provider_candles(
    candles: list[CandleInput],
) -> list[ProviderCandle]:
    """Convert synthetic persistence inputs into provider candles."""

    return [
        ProviderCandle(
            open_time=candle.open_time,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
            is_complete=candle.is_complete,
        )
        for candle in candles
    ]


def _simulated_database_error(
    message: str,
) -> OperationalError:
    """Construct a controlled database exception for failure testing."""

    return OperationalError(
        None,
        None,
        RuntimeError(message),
    )


def _inject_transaction_failure(
    case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    *,
    failure_position: str,
) -> Mock:
    """Inject a failure before or after the real batch transaction commits."""

    if failure_position not in ("before_commit", "after_commit"):
        raise ValueError("Unsupported failure position")

    real_factory = case.session_factory
    transaction_count = 0

    @contextmanager
    def controlled_begin() -> Iterator[Session]:
        """Wrap actual PostgreSQL transactions with controlled failures."""

        nonlocal transaction_count

        transaction_count += 1
        current_transaction = transaction_count

        # Transaction A is first, Transaction B is second,
        # and reconciliation is third.
        with real_factory.begin() as session:
            yield session

            # Raising inside the real transaction triggers rollback.
            if current_transaction == 2 and failure_position == "before_commit":
                raise _simulated_database_error("Simulated failure before commit")

        # Reaching this point means the real transaction committed.
        if current_transaction == 2 and failure_position == "after_commit":
            raise _simulated_database_error("Simulated lost commit confirmation")

    # Replace only the service's factory boundary.
    # All actual database work still uses the real factory.
    controlled_factory = Mock(wraps=real_factory)
    controlled_factory.begin.side_effect = controlled_begin

    monkeypatch.setattr(
        case.service,
        "_session_factory",
        controlled_factory,
    )

    return controlled_factory


@pytest.mark.parametrize(
    "empty_batch",
    [False, True],
)
def test_ingest_recovers_committed_result_after_confirmation_loss(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
    empty_batch: bool,
) -> None:
    """Recover a real committed result after simulated confirmation loss."""

    case = ingestion_case

    candles = [] if empty_batch else normalized_batch

    case.provider.fetch_candles.return_value = _as_provider_candles(candles)

    controlled_factory = _inject_transaction_failure(
        case,
        monkeypatch,
        failure_position="after_commit",
    )

    # Execute the actual public ingestion workflow.
    result = case.service.ingest(case.request)

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    if empty_batch:
        assert result.status == ImportStatus.PARTIAL
        assert result.received_count == 0
        assert result.processed_count == 0
        assert result.last_committed_open_time is None
        assert result.error_message is not None

        assert state.record.status == "partial"
        assert len(state.candles) == 0
        assert len(state.revisions) == 0

    else:
        assert result.status == ImportStatus.COMPLETED
        assert result.received_count == 3
        assert result.inserted_count == 3
        assert result.duplicate_count == 0
        assert result.correction_count == 0

        assert state.record.status == "completed"
        assert state.record.inserted_count == 3

        assert len(state.candles) == 3
        assert len(state.revisions) == 3

        assert state.record.last_committed_open_time == normalized_batch[-1].open_time

        assert all(
            revision.import_id == result.import_id for revision in state.revisions
        )

    # Initialization, persistence and reconciliation only.
    assert controlled_factory.begin.call_count == 3

    # Recovery must not repeat provider retrieval.
    case.provider.fetch_candles.assert_called_once_with(case.request.market_request)

    # Confirm that the public result matches durable database metadata.
    assert case.service._build_ingestion_result(state.record) == result


def test_ingest_finalizes_failure_after_real_batch_rollback(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Record failure after the actual batch transaction rolls back."""

    case = ingestion_case

    case.provider.fetch_candles.return_value = _as_provider_candles(normalized_batch)

    controlled_factory = _inject_transaction_failure(
        case,
        monkeypatch,
        failure_position="before_commit",
    )

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 3
    assert result.processed_count == 0
    assert result.invalid_count == 0
    assert result.unprocessed_count == 3
    assert result.last_committed_open_time is None

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    # All attempted candle and revision writes must roll back.
    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    # Reconciliation must durably record the failed import.
    assert state.record.status == "failed"
    assert state.record.received_count == 3
    assert state.record.inserted_count == 0
    assert state.record.duplicate_count == 0
    assert state.record.correction_count == 0
    assert state.record.invalid_count == 0

    assert state.record.finished_at is not None
    assert state.record.last_committed_open_time is None
    assert state.record.error_message == result.error_message

    assert controlled_factory.begin.call_count == 3

    case.provider.fetch_candles.assert_called_once()

    assert case.service._build_ingestion_result(state.record) == result


def test_ingest_finalizes_unauthorized_correction_failure(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Preserve original financial data after an unauthorized correction."""

    case = ingestion_case

    # Commit an existing candle before the new ingestion.
    original = normalized_batch[1]

    first_result = _persist_new_import(
        case,
        [original],
    )

    corrected = replace(
        original,
        close=original.close + Decimal("1.00"),
    )

    incoming = [
        normalized_batch[0],
        corrected,
        normalized_batch[2],
    ]

    case.provider.fetch_candles.return_value = _as_provider_candles(incoming)

    # The original request does not authorize corrections.
    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 3
    assert result.processed_count == 0
    assert result.invalid_count == 0

    assert result.error_message is not None
    assert "HistoricalCorrectionRequiredError" in result.error_message

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    # The previously committed candle must remain unchanged.
    assert len(state.candles) == 1
    assert len(state.revisions) == 1

    stored = state.candles[0]

    assert stored.open_time == original.open_time
    assert stored.close == original.close
    assert stored.current_revision_number == 1

    # Preserve the original candle's provenance.
    assert state.revisions[0].import_id == first_result.import_id

    assert state.record.status == "failed"
    assert state.record.received_count == 3
    assert state.record.inserted_count == 0
    assert state.record.last_committed_open_time is None


def test_reconcile_preserves_mismatched_committed_import(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Reject mismatched terminal evidence without modifying committed data."""

    case = ingestion_case

    committed = _persist_new_import(
        case,
        normalized_batch,
    )

    # Construct valid result metadata that differs from the actual commit.
    expected = replace(
        committed,
        inserted_count=2,
        duplicate_count=1,
    )

    before = _read_persistence_state(
        case,
        committed.import_id,
    )

    with pytest.raises(
        ImportFinalizationError,
        match="terminal result mismatch",
    ):
        case.service._reconcile_persistence_outcome(
            import_id=committed.import_id,
            series_id=case.series_id,
            request=case.request,
            received_count=3,
            error=_simulated_database_error("Simulated commit uncertainty"),
            expected_result=expected,
        )

    after = _read_persistence_state(
        case,
        committed.import_id,
    )

    assert len(after.candles) == 3
    assert len(after.revisions) == 3

    assert after.record.status == "completed"
    assert after.record.inserted_count == 3
    assert after.record.duplicate_count == 0
    assert after.record.error_message is None

    assert after.record.finished_at == before.record.finished_at

    assert case.service._build_ingestion_result(after.record) == committed

    assert [candle.id for candle in after.candles] == [
        candle.id for candle in before.candles
    ]

    assert [revision.id for revision in after.revisions] == [
        revision.id for revision in before.revisions
    ]


def test_reconcile_preserves_state_when_inspection_fails(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expose inspection uncertainty without altering committed records."""

    case = ingestion_case

    committed = _persist_new_import(
        case,
        normalized_batch,
    )

    database_error = _simulated_database_error(
        "Simulated reconciliation inspection failure"
    )

    def fail_inspection(
        repository: MarketDataImportRepository,
        import_id: int,
    ) -> MarketDataImport | None:
        """Simulate a database error during locked inspection."""

        raise database_error

    monkeypatch.setattr(
        MarketDataImportRepository,
        "get_by_id_for_update",
        fail_inspection,
    )

    with pytest.raises(
        ImportFinalizationError,
        match="Could not reconcile persistence outcome",
    ) as captured:
        case.service._reconcile_persistence_outcome(
            import_id=committed.import_id,
            series_id=case.series_id,
            request=case.request,
            received_count=3,
            error=_simulated_database_error("Simulated commit uncertainty"),
            expected_result=committed,
        )

    assert captured.value.__cause__ is database_error

    # Inspect actual committed records through an independent session.
    state = _read_persistence_state(
        case,
        committed.import_id,
    )

    assert state.record.status == "completed"
    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    assert case.service._build_ingestion_result(state.record) == committed


def test_reconcile_rolls_back_failure_metadata_on_error(
    ingestion_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Roll back reconciliation when failure recording cannot complete."""

    case = ingestion_case

    import_id, series_id = case.service._initialize_import(case.request)

    original_mark_failed = MarketDataImportRepository.mark_failed

    database_error = _simulated_database_error(
        "Simulated failure after marking import failed"
    )

    def fail_after_transition(
        repository: MarketDataImportRepository,
        record: MarketDataImport,
        *,
        error_message: str,
    ) -> None:
        """Raise after the actual failed transition has been flushed."""

        original_mark_failed(
            repository,
            record,
            error_message=error_message,
        )

        assert record.status == "failed"
        assert record.received_count == 3
        assert record.finished_at is not None

        # Interrupt the real transaction before commit.
        raise database_error

    monkeypatch.setattr(
        MarketDataImportRepository,
        "mark_failed",
        fail_after_transition,
    )

    with pytest.raises(
        ImportFinalizationError,
        match="Could not reconcile persistence outcome",
    ) as captured:
        case.service._reconcile_persistence_outcome(
            import_id=import_id,
            series_id=series_id,
            request=case.request,
            received_count=3,
            error=_simulated_database_error("Original persistence failure"),
        )

    assert captured.value.__cause__ is database_error

    state = _read_persistence_state(
        case,
        import_id,
    )

    # No failure metadata may survive the interrupted transaction.
    _assert_unprocessed_import(state.record)

    assert len(state.candles) == 0
    assert len(state.revisions) == 0


# ============================================================
# Phase 4.6.7.5 — Complete failure handling verification
# ============================================================


@pytest.mark.parametrize(
    "error_class",
    [
        ProviderTimeoutError,
        ProviderConnectionError,
        InvalidProviderResponseError,
    ],
)
def test_ingest_commits_provider_failure_metadata(
    ingestion_case: SimpleNamespace,
    error_class: type[Exception],
) -> None:
    """Durably record known provider failures without writing candles."""

    case = ingestion_case

    # Simulate a known external provider failure.
    case.provider.fetch_candles.side_effect = error_class("Simulated provider failure")

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 0
    assert result.invalid_count == 0
    assert result.processed_count == 0
    assert result.last_committed_open_time is None

    assert result.error_message == (
        f"{error_class.__name__}: Simulated provider failure"
    )

    # Verify committed database state independently.
    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    record = state.record

    assert record.status == "failed"
    assert record.started_at is not None
    assert record.finished_at is not None
    assert record.finished_at >= record.started_at

    assert record.updated_at == record.finished_at
    assert record.heartbeat_at == record.finished_at

    assert case.service._build_ingestion_result(record) == result

    # Provider retrieval must not be repeated.
    case.provider.fetch_candles.assert_called_once_with(case.request.market_request)


@pytest.mark.parametrize(
    ("scenario", "expected_error"),
    [
        ("precision", "CandlePrecisionLossError"),
        ("alignment", "CandleTimestampAlignmentError"),
        ("overflow", "CandleNumericOverflowError"),
    ],
)
def test_ingest_commits_normalization_failure_metadata(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    scenario: str,
    expected_error: str,
) -> None:
    """Reject invalid financial batches and persist failure counters."""

    case = ingestion_case

    provider_candles = _as_provider_candles(normalized_batch)

    original = provider_candles[1]

    # Introduce one normalization violation into the middle candle.
    if scenario == "precision":
        invalid_candle = replace(
            original,
            close=(original.close + Decimal("0.000000001")),
        )

    elif scenario == "alignment":
        invalid_candle = replace(
            original,
            open_time=(original.open_time + timedelta(minutes=15)),
        )

    else:
        invalid_candle = replace(
            original,
            volume=Decimal("10000000000000000"),
        )

    provider_candles[1] = invalid_candle

    case.provider.fetch_candles.return_value = provider_candles

    # Execute actual provider validation and normalization.
    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED

    assert result.received_count == 3
    assert result.invalid_count == 1
    assert result.processed_count == 0
    assert result.unprocessed_count == 2

    assert result.last_committed_open_time is None

    assert result.error_message is not None
    assert expected_error in result.error_message

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    # Normalization failure must prevent all candle persistence.
    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    assert state.record.status == "failed"
    assert state.record.received_count == 3
    assert state.record.invalid_count == 1
    assert state.record.inserted_count == 0
    assert state.record.duplicate_count == 0
    assert state.record.correction_count == 0
    assert state.record.finished_at is not None

    assert case.service._build_ingestion_result(state.record) == result

    case.provider.fetch_candles.assert_called_once()


@pytest.mark.parametrize(
    "scenario",
    ["duplicate", "unordered"],
)
def test_ingest_rejects_invalid_provider_collection(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    scenario: str,
) -> None:
    """Reject malformed candle collections before normalization."""

    case = ingestion_case

    provider_candles = _as_provider_candles(normalized_batch)

    if scenario == "duplicate":
        provider_candles[1] = provider_candles[0]

    else:
        provider_candles.reverse()

    case.provider.fetch_candles.return_value = provider_candles

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED

    # Retrieval did not return a successfully validated collection.
    assert result.received_count == 0
    assert result.invalid_count == 0
    assert result.processed_count == 0

    assert result.error_message is not None
    assert "InvalidProviderResponseError" in result.error_message

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert state.record.status == "failed"
    assert state.record.received_count == 0

    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    assert case.service._build_ingestion_result(state.record) == result


def test_ingest_rolls_back_failure_finalization_on_error(
    ingestion_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve the running import when failure finalization rolls back."""

    case = ingestion_case

    case.provider.fetch_candles.side_effect = ProviderTimeoutError("Provider timed out")

    original_mark_failed = MarketDataImportRepository.mark_failed

    database_error = _simulated_database_error("Failure finalization interrupted")

    def fail_after_transition(
        repository: MarketDataImportRepository,
        record: MarketDataImport,
        *,
        error_message: str,
    ) -> None:
        """Interrupt Transaction C after its failed transition is flushed."""

        original_mark_failed(
            repository,
            record,
            error_message=error_message,
        )

        assert record.status == "failed"
        assert record.finished_at is not None

        # Interrupt the transaction before commit.
        raise database_error

    monkeypatch.setattr(
        MarketDataImportRepository,
        "mark_failed",
        fail_after_transition,
    )

    with pytest.raises(
        ImportFinalizationError,
        match="Could not confirm failure finalization",
    ) as captured:
        case.service.ingest(case.request)

    assert captured.value.__cause__ is database_error

    assert "ProviderTimeoutError" in str(captured.value)

    # Find the import committed by Transaction A.
    with case.session_factory() as session:
        records = session.scalars(
            select(MarketDataImport).where(MarketDataImport.series_id == case.series_id)
        ).all()

        assert len(records) == 1

        import_id = records[0].id

    state = _read_persistence_state(
        case,
        import_id,
    )

    # Transaction C did not commit its changes.
    _assert_unprocessed_import(state.record)

    assert len(state.candles) == 0
    assert len(state.revisions) == 0


def test_ingest_preserves_unexpected_programming_error(
    ingestion_case: SimpleNamespace,
) -> None:
    """Propagate an unexpected defect without false failure finalization."""

    case = ingestion_case

    programming_error = NameError("Unexpected provider implementation defect")

    case.provider.fetch_candles.side_effect = programming_error

    with pytest.raises(NameError) as captured:
        case.service.ingest(case.request)

    assert captured.value is programming_error

    # Transaction A committed before retrieval began.
    with case.session_factory() as session:
        records = session.scalars(
            select(MarketDataImport).where(MarketDataImport.series_id == case.series_id)
        ).all()

        assert len(records) == 1

        import_id = records[0].id

    state = _read_persistence_state(
        case,
        import_id,
    )

    # Do not misrepresent an unexpected defect as a handled failure.
    _assert_unprocessed_import(state.record)

    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    case.provider.fetch_candles.assert_called_once()


# ============================================================
# Phase 4.6.8.3 — Successful public ingestion integration
# ============================================================


def test_ingest_commits_successful_initial_batch(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Execute the complete public ingestion workflow successfully."""

    case = ingestion_case

    # Configure deterministic provider data.
    case.provider.fetch_candles.return_value = _as_provider_candles(normalized_batch)

    # Execute the complete public ingestion workflow.
    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.is_successful is True

    assert result.series_id == case.series_id
    assert result.received_count == 3
    assert result.inserted_count == 3
    assert result.duplicate_count == 0
    assert result.correction_count == 0
    assert result.invalid_count == 0

    assert result.processed_count == 3
    assert result.unprocessed_count == 0

    assert result.error_message is None

    assert result.last_committed_open_time == normalized_batch[-1].open_time

    # Independently inspect committed database records.
    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    # Verify every stored financial value.
    for stored, expected in zip(
        state.candles,
        normalized_batch,
        strict=True,
    ):
        assert stored.series_id == case.series_id
        assert stored.timeframe == "H1"
        assert stored.open_time == expected.open_time

        assert stored.open == expected.open
        assert stored.high == expected.high
        assert stored.low == expected.low
        assert stored.close == expected.close
        assert stored.volume == expected.volume

        assert stored.is_complete == expected.is_complete
        assert stored.current_revision_number == 1

    # Verify initial revision provenance.
    for revision in state.revisions:
        assert revision.revision_number == 1
        assert revision.import_id == result.import_id
        assert revision.reason == "initial_import"

    # Verify the returned result matches the committed import.
    assert case.service._build_ingestion_result(state.record) == result

    case.provider.fetch_candles.assert_called_once_with(case.request.market_request)


def test_ingest_identical_reimport_is_idempotent(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Reimport identical historical data without duplicate storage."""

    case = ingestion_case

    case.provider.fetch_candles.return_value = _as_provider_candles(normalized_batch)

    # Execute two independent imports of identical market data.
    first = case.service.ingest(case.request)
    second = case.service.ingest(case.request)

    assert first.status == ImportStatus.COMPLETED
    assert second.status == ImportStatus.COMPLETED

    assert first.import_id != second.import_id

    assert first.inserted_count == 3

    assert second.received_count == 3
    assert second.inserted_count == 0
    assert second.duplicate_count == 3
    assert second.correction_count == 0
    assert second.invalid_count == 0

    assert second.processed_count == 3

    state = _read_persistence_state(
        case,
        second.import_id,
    )

    # Only one canonical record per candle may exist.
    assert len(state.candles) == 3

    # Identical data must not create new revisions.
    assert len(state.revisions) == 3

    assert all(candle.current_revision_number == 1 for candle in state.candles)

    # Original provenance must remain unchanged.
    assert all(revision.import_id == first.import_id for revision in state.revisions)

    assert second.last_committed_open_time == normalized_batch[-1].open_time

    assert case.service._build_ingestion_result(state.record) == second

    assert case.provider.fetch_candles.call_count == 2


def test_ingest_commits_mixed_candle_outcomes(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Classify insertions, duplicates and authorized corrections."""

    case = ingestion_case

    # Initially import only the first two candles.
    case.provider.fetch_candles.return_value = _as_provider_candles(
        normalized_batch[:2]
    )

    first = case.service.ingest(case.request)

    assert first.inserted_count == 2

    # Prepare one unchanged candle, one correction and one new candle.
    original = normalized_batch[1]

    corrected = replace(
        original,
        close=original.close + Decimal("1.00"),
    )

    incoming = [
        normalized_batch[0],
        corrected,
        normalized_batch[2],
    ]

    case.provider.fetch_candles.return_value = _as_provider_candles(incoming)

    # Explicitly authorize historical corrections.
    correction_request = replace(
        case.request,
        accept_correction=True,
    )

    second = case.service.ingest(correction_request)

    assert second.status == ImportStatus.COMPLETED
    assert second.received_count == 3

    assert second.inserted_count == 1
    assert second.duplicate_count == 1
    assert second.correction_count == 1
    assert second.invalid_count == 0

    assert second.processed_count == 3
    assert second.unprocessed_count == 0

    state = _read_persistence_state(
        case,
        second.import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 4

    unchanged = state.candles[0]
    updated = state.candles[1]
    inserted = state.candles[2]

    assert unchanged.current_revision_number == 1
    assert updated.current_revision_number == 2
    assert inserted.current_revision_number == 1

    assert updated.close == corrected.close

    # Inspect the complete history of the corrected candle.
    correction_history = [
        revision for revision in state.revisions if revision.candle_id == updated.id
    ]

    assert len(correction_history) == 2

    assert correction_history[0].close == original.close
    assert correction_history[0].import_id == first.import_id
    assert correction_history[0].revision_number == 1

    assert correction_history[1].close == corrected.close
    assert correction_history[1].import_id == second.import_id
    assert correction_history[1].revision_number == 2
    assert correction_history[1].reason == "accepted_correction"

    # The newly inserted candle belongs to the second import.
    inserted_history = [
        revision for revision in state.revisions if revision.candle_id == inserted.id
    ]

    assert len(inserted_history) == 1
    assert inserted_history[0].import_id == second.import_id
    assert inserted_history[0].reason == "initial_import"

    assert second.last_committed_open_time == normalized_batch[-1].open_time

    assert case.service._build_ingestion_result(state.record) == second

    assert case.provider.fetch_candles.call_count == 2


def test_ingest_commits_normal_empty_response_as_partial(
    ingestion_case: SimpleNamespace,
) -> None:
    """Finalize an empty historical response without claiming coverage."""

    case = ingestion_case

    # An empty collection is a valid provider response.
    case.provider.fetch_candles.return_value = []

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.PARTIAL
    assert result.is_successful is False

    assert result.received_count == 0
    assert result.inserted_count == 0
    assert result.duplicate_count == 0
    assert result.correction_count == 0
    assert result.invalid_count == 0

    assert result.processed_count == 0
    assert result.unprocessed_count == 0

    assert result.last_committed_open_time is None
    assert result.error_message is not None

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 0
    assert len(state.revisions) == 0

    assert state.record.status == "partial"
    assert state.record.finished_at is not None

    assert case.service._build_ingestion_result(state.record) == result

    case.provider.fetch_candles.assert_called_once_with(case.request.market_request)


def test_ingest_preserves_optional_candle_attributes(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
) -> None:
    """Preserve missing volume, zero volume and candle completeness."""

    case = ingestion_case

    provider_candles = _as_provider_candles(normalized_batch)

    # Distinguish missing volume from an explicit zero.
    provider_candles[0] = replace(
        provider_candles[0],
        volume=None,
    )

    provider_candles[1] = replace(
        provider_candles[1],
        volume=Decimal("0"),
    )

    # Preserve the provider's completeness flag.
    provider_candles[2] = replace(
        provider_candles[2],
        is_complete=False,
    )

    case.provider.fetch_candles.return_value = provider_candles

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.received_count == 3
    assert result.inserted_count == 3

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert len(state.candles) == 3
    assert len(state.revisions) == 3

    assert state.candles[0].volume is None
    assert state.candles[1].volume == Decimal("0")

    assert state.candles[0].is_complete is True
    assert state.candles[1].is_complete is True
    assert state.candles[2].is_complete is False

    # Initial revisions must preserve the same attributes.
    revisions_by_candle = {revision.candle_id: revision for revision in state.revisions}

    for candle in state.candles:
        revision = revisions_by_candle[candle.id]

        assert revision.volume == candle.volume
        assert revision.is_complete == candle.is_complete

    assert case.service._build_ingestion_result(state.record) == result


def test_ingest_fetches_provider_data_outside_transactions(
    ingestion_case: SimpleNamespace,
    normalized_batch: list[CandleInput],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure provider retrieval does not hold an ingestion transaction."""

    case = ingestion_case

    real_factory = case.session_factory

    transaction_active = False
    execution_order: list[str] = []

    @contextmanager
    def tracked_begin() -> Iterator[Session]:
        """Track actual ingestion transaction lifetimes."""

        nonlocal transaction_active

        assert transaction_active is False

        execution_order.append("transaction_begin")
        transaction_active = True

        try:
            # Execute the actual PostgreSQL transaction.
            with real_factory.begin() as session:
                yield session

        finally:
            transaction_active = False
            execution_order.append("transaction_end")

    tracked_factory = Mock(wraps=real_factory)
    tracked_factory.begin.side_effect = tracked_begin

    monkeypatch.setattr(
        case.service,
        "_session_factory",
        tracked_factory,
    )

    def fetch_provider_data(
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Verify transaction state when provider retrieval executes."""

        assert request == case.request.market_request

        # No service-managed ingestion transaction may remain active.
        assert transaction_active is False

        execution_order.append("provider_fetch")

        # Transaction A must already be visible independently.
        with real_factory() as session:
            imports = session.scalars(
                select(MarketDataImport).where(
                    MarketDataImport.series_id == case.series_id
                )
            ).all()

            assert len(imports) == 1
            assert imports[0].status == "running"

        return _as_provider_candles(normalized_batch)

    case.provider.fetch_candles.side_effect = fetch_provider_data

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.COMPLETED
    assert result.inserted_count == 3

    assert execution_order == [
        "transaction_begin",
        "transaction_end",
        "provider_fetch",
        "transaction_begin",
        "transaction_end",
    ]

    assert transaction_active is False

    # Only initialization and successful persistence are necessary.
    assert tracked_factory.begin.call_count == 2

    case.provider.fetch_candles.assert_called_once()

    state = _read_persistence_state(
        case,
        result.import_id,
    )

    assert case.service._build_ingestion_result(state.record) == result
