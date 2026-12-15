from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.exc import (
    IntegrityError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    CandleNumericOverflowError,
    CandlePrecisionLossError,
    CandleTimestampAlignmentError,
    ImportFinalizationError,
    ImportLifecycleError,
    InactiveMarketDataIdentityError,
    InstrumentNotFoundError,
    InvalidCandleValueError,
    InvalidProviderResponseError,
    MarketDataIngestionError,
    MarketDataSeriesNotFoundError,
    MarketDataSourceNotFoundError,
    PersistenceCommitUncertainError,
    ProviderConnectionError,
    ProviderTimeoutError,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionExecutionContext,
    IngestionRequest,
    IngestionResult,
)
from app.market_data.provider import MarketDataProvider
from app.models.market_data_import import MarketDataImport
from app.services.market_candle_write_service import (
    CandleInput,
    HistoricalCorrectionRequiredError,
)
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)

# ============================================================
# Shared market data request fixture
# ============================================================


@pytest.fixture
def market_request() -> MarketDataRequest:
    """Create a valid historical market data request."""

    start = datetime(2026, 11, 16, tzinfo=timezone.utc)

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=start,
        end_time=start + timedelta(days=1),
    )


# ============================================================
# Phase 4.6.3 — Market data identity resolution
# ============================================================


@pytest.fixture
def identity_case(
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    """Create an ingestion service with mocked identity repositories."""

    session = Mock(spec=Session)
    session_factory = Mock(spec=sessionmaker)

    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = "dukascopy"

    # Define illustrative registered database identities.
    instrument = SimpleNamespace(
        id=10,
        is_active=True,
    )

    source = SimpleNamespace(
        id=20,
        is_active=True,
    )

    series = SimpleNamespace(id=30)

    # Configure repository responses.
    instrument_repository = Mock()
    instrument_repository.get_by_symbol.return_value = instrument

    source_repository = Mock()
    source_repository.get_by_code.return_value = source

    series_repository = Mock()
    series_repository.get_by_identity.return_value = series

    # Replace repository constructors at their usage location.
    # Patch repository constructors at their new usage location.
    module_path = "app.services.market_data_identity_service"

    monkeypatch.setattr(
        f"{module_path}.InstrumentRepository",
        Mock(return_value=instrument_repository),
    )

    monkeypatch.setattr(
        f"{module_path}.MarketDataSourceRepository",
        Mock(return_value=source_repository),
    )

    monkeypatch.setattr(
        f"{module_path}.MarketDataSeriesRepository",
        Mock(return_value=series_repository),
    )

    service = MarketDataIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    return SimpleNamespace(
        service=service,
        session=session,
        session_factory=session_factory,
        provider=provider,
        instrument=instrument,
        source=source,
        series=series,
        instrument_repository=instrument_repository,
        source_repository=source_repository,
        series_repository=series_repository,
    )


def test_resolves_registered_series(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Resolve a registered series using its complete identity."""

    case = identity_case

    result = case.service._resolve_series_id(
        case.session,
        market_request,
    )

    assert result == 30

    case.instrument_repository.get_by_symbol.assert_called_once_with("XAU/USD")

    case.source_repository.get_by_code.assert_called_once_with("dukascopy")

    case.series_repository.get_by_identity.assert_called_once_with(
        instrument_id=10,
        source_id=20,
        feed_code="default",
        quote_type="bid",
    )

    # Identity resolution must not retrieve external candles.
    case.provider.fetch_candles.assert_not_called()

    # Identity resolution must reuse the supplied session.
    case.session_factory.assert_not_called()


def test_rejects_unknown_instrument(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Reject requests for unregistered instruments."""

    case = identity_case

    case.instrument_repository.get_by_symbol.return_value = None

    with pytest.raises(InstrumentNotFoundError):
        case.service._resolve_series_id(
            case.session,
            market_request,
        )

    case.source_repository.get_by_code.assert_not_called()
    case.series_repository.get_by_identity.assert_not_called()


def test_rejects_inactive_instrument(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Reject requests for disabled instruments."""

    case = identity_case

    case.instrument.is_active = False

    with pytest.raises(InactiveMarketDataIdentityError):
        case.service._resolve_series_id(
            case.session,
            market_request,
        )

    case.source_repository.get_by_code.assert_not_called()


def test_rejects_unknown_source(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Reject requests from unregistered providers."""

    case = identity_case

    case.source_repository.get_by_code.return_value = None

    with pytest.raises(MarketDataSourceNotFoundError):
        case.service._resolve_series_id(
            case.session,
            market_request,
        )

    case.series_repository.get_by_identity.assert_not_called()


def test_rejects_inactive_source(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Reject requests from disabled market data providers."""

    case = identity_case

    case.source.is_active = False

    with pytest.raises(InactiveMarketDataIdentityError):
        case.service._resolve_series_id(
            case.session,
            market_request,
        )

    case.series_repository.get_by_identity.assert_not_called()


def test_rejects_unregistered_series(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Reject requests without a matching registered series."""

    case = identity_case

    case.series_repository.get_by_identity.return_value = None

    with pytest.raises(MarketDataSeriesNotFoundError):
        case.service._resolve_series_id(
            case.session,
            market_request,
        )

    case.provider.fetch_candles.assert_not_called()


def test_identity_resolution_does_not_create_records(
    identity_case: SimpleNamespace,
    market_request: MarketDataRequest,
) -> None:
    """Ensure identity resolution remains a lookup-only operation."""

    case = identity_case

    case.service._resolve_series_id(
        case.session,
        market_request,
    )

    case.instrument_repository.add.assert_not_called()
    case.source_repository.add.assert_not_called()
    case.series_repository.add.assert_not_called()

    case.session.commit.assert_not_called()
    case.session.rollback.assert_not_called()
    case.session.close.assert_not_called()


# ============================================================
# Phase 4.6.4.2 — Import initialization transaction
# ============================================================


@pytest.fixture
def initialization_case(
    monkeypatch: pytest.MonkeyPatch,
    market_request: MarketDataRequest,
) -> SimpleNamespace:
    """Configure mocked dependencies for import initialization."""

    session = Mock(spec=Session)

    # Simulate the session factory transaction context manager.
    transaction = MagicMock()
    transaction.__enter__.return_value = session
    transaction.__exit__.return_value = False

    session_factory = Mock(spec=sessionmaker)
    session_factory.begin.return_value = transaction

    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = "dukascopy"

    service = MarketDataIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    request = IngestionRequest(
        market_request=market_request,
    )

    # Simulate successful market data series resolution.
    resolve_series = Mock(return_value=30)

    monkeypatch.setattr(
        service,
        "_resolve_series_id",
        resolve_series,
    )

    # Simulate a newly registered import.
    record = SimpleNamespace(
        id=50,
        status="pending",
    )

    import_repository = Mock()
    import_repository.create.return_value = record

    repository_constructor = Mock(return_value=import_repository)

    monkeypatch.setattr(
        "app.services.market_data_ingestion_service.MarketDataImportRepository",
        repository_constructor,
    )

    return SimpleNamespace(
        service=service,
        request=request,
        session=session,
        session_factory=session_factory,
        transaction=transaction,
        provider=provider,
        record=record,
        resolve_series=resolve_series,
        import_repository=import_repository,
        repository_constructor=repository_constructor,
    )


def test_initialize_import_returns_identifiers(
    initialization_case: SimpleNamespace,
) -> None:
    """Return initialized import and series identifiers."""

    case = initialization_case

    result = case.service._initialize_import(case.request)

    assert result == (50, 30)

    case.session_factory.begin.assert_called_once_with()

    case.resolve_series.assert_called_once_with(
        case.session,
        case.request.market_request,
    )

    case.repository_constructor.assert_called_once_with(case.session)

    case.import_repository.create.assert_called_once_with(
        series_id=30,
        timeframe="H1",
        requested_start=case.request.market_request.start_time,
        requested_end=case.request.market_request.end_time,
    )

    case.import_repository.mark_running.assert_called_once_with(case.record)

    case.transaction.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )


def test_initialize_import_does_not_fetch_candles(
    initialization_case: SimpleNamespace,
) -> None:
    """Keep provider retrieval outside import initialization."""

    case = initialization_case

    case.service._initialize_import(case.request)

    case.provider.fetch_candles.assert_not_called()


def test_initialize_import_delegates_transaction_management(
    initialization_case: SimpleNamespace,
) -> None:
    """Delegate transaction ownership to the context manager."""

    case = initialization_case

    case.service._initialize_import(case.request)

    case.transaction.__enter__.assert_called_once()
    case.transaction.__exit__.assert_called_once()

    # The context manager owns these operations.
    case.session.commit.assert_not_called()
    case.session.rollback.assert_not_called()
    case.session.close.assert_not_called()


def test_initialize_import_propagates_identity_failure(
    initialization_case: SimpleNamespace,
) -> None:
    """Abort initialization when identity resolution fails."""

    case = initialization_case

    case.resolve_series.side_effect = InstrumentNotFoundError(
        "Instrument is not registered"
    )

    with pytest.raises(InstrumentNotFoundError):
        case.service._initialize_import(case.request)

    case.repository_constructor.assert_not_called()
    case.import_repository.create.assert_not_called()
    case.import_repository.mark_running.assert_not_called()
    case.provider.fetch_candles.assert_not_called()

    # Verify the exception reaches the transaction context manager.
    exception_type, exception, traceback = case.transaction.__exit__.call_args.args

    assert exception_type is InstrumentNotFoundError
    assert isinstance(exception, InstrumentNotFoundError)
    assert traceback is not None


def test_initialize_import_propagates_creation_failure(
    initialization_case: SimpleNamespace,
) -> None:
    """Abort initialization when import creation fails."""

    case = initialization_case

    case.import_repository.create.side_effect = RuntimeError("Import creation failed")

    with pytest.raises(
        RuntimeError,
        match="Import creation failed",
    ):
        case.service._initialize_import(case.request)

    case.import_repository.mark_running.assert_not_called()
    case.provider.fetch_candles.assert_not_called()

    assert case.transaction.__exit__.call_args.args[0] is RuntimeError


def test_initialize_import_propagates_transition_failure(
    initialization_case: SimpleNamespace,
) -> None:
    """Abort initialization when the running transition fails."""

    case = initialization_case

    case.import_repository.mark_running.side_effect = ValueError(
        "Only pending imports can be started"
    )

    with pytest.raises(
        ValueError,
        match="Only pending imports",
    ):
        case.service._initialize_import(case.request)

    case.import_repository.create.assert_called_once()
    case.provider.fetch_candles.assert_not_called()

    assert case.transaction.__exit__.call_args.args[0] is ValueError


def test_initialize_import_propagates_commit_failure(
    initialization_case: SimpleNamespace,
) -> None:
    """Prevent successful results when transaction context exit fails."""

    case = initialization_case

    # Simulate a transaction commit failure.
    case.transaction.__exit__.side_effect = RuntimeError("Commit failed")

    with pytest.raises(
        RuntimeError,
        match="Commit failed",
    ):
        case.service._initialize_import(case.request)

    case.import_repository.create.assert_called_once()
    case.import_repository.mark_running.assert_called_once()
    case.provider.fetch_candles.assert_not_called()


# ============================================================
# Phase 4.6.5 — Provider retrieval orchestration
# ============================================================


@pytest.fixture
def retrieval_case(
    market_request: MarketDataRequest,
) -> SimpleNamespace:
    """Configure controlled provider responses for retrieval tests."""

    session_factory = Mock(spec=sessionmaker)

    provider = Mock(spec=MarketDataProvider)
    provider.provider_code = "dukascopy"

    service = MarketDataIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    # Construct synthetic, financially valid provider candles.
    first = ProviderCandle(
        open_time=market_request.start_time,
        open=Decimal("3899.992"),
        high=Decimal("3900.252"),
        low=Decimal("3882.325"),
        close=Decimal("3888.943"),
        volume=Decimal("3.68862"),
        is_complete=True,
    )

    second = replace(
        first,
        open_time=first.open_time + timedelta(hours=1),
    )

    third = replace(
        first,
        open_time=first.open_time + timedelta(hours=2),
    )

    candles = [first, second, third]

    provider.fetch_candles.return_value = candles

    return SimpleNamespace(
        service=service,
        provider=provider,
        session_factory=session_factory,
        request=market_request,
        candles=candles,
    )


def test_fetch_candles_returns_provider_response(
    retrieval_case: SimpleNamespace,
) -> None:
    """Retrieve canonical candles using the original request."""

    case = retrieval_case

    result = case.service._fetch_candles(case.request)

    assert result == case.candles

    case.provider.fetch_candles.assert_called_once_with(case.request)


def test_fetch_candles_does_not_open_database_session(
    retrieval_case: SimpleNamespace,
) -> None:
    """Keep provider retrieval independent of database operations."""

    case = retrieval_case

    case.service._fetch_candles(case.request)

    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()


def test_fetch_candles_preserves_empty_response(
    retrieval_case: SimpleNamespace,
) -> None:
    """Preserve empty responses for later coverage classification."""

    case = retrieval_case

    case.provider.fetch_candles.return_value = []

    result = case.service._fetch_candles(case.request)

    assert result == []


def test_fetch_candles_allows_possible_coverage_gaps(
    retrieval_case: SimpleNamespace,
) -> None:
    """Allow ordered candles with gaps for later quality assessment."""

    case = retrieval_case

    candles = [
        case.candles[0],
        case.candles[2],
    ]

    case.provider.fetch_candles.return_value = candles

    assert case.service._fetch_candles(case.request) == candles


@pytest.mark.parametrize(
    "invalid_response",
    [None, {}, "invalid", (), 123],
)
def test_fetch_candles_rejects_invalid_collection(
    retrieval_case: SimpleNamespace,
    invalid_response: object,
) -> None:
    """Reject responses that violate the provider list contract."""

    case = retrieval_case

    case.provider.fetch_candles.return_value = invalid_response

    with pytest.raises(
        InvalidProviderResponseError,
        match="Provider must return a list",
    ):
        case.service._fetch_candles(case.request)


@pytest.mark.parametrize(
    "invalid_candle",
    [None, {}, "invalid", 123],
)
def test_fetch_candles_rejects_invalid_candle_object(
    retrieval_case: SimpleNamespace,
    invalid_candle: object,
) -> None:
    """Reject non-ProviderCandle objects in the returned collection."""

    case = retrieval_case

    case.provider.fetch_candles.return_value = [
        case.candles[0],
        invalid_candle,
    ]

    with pytest.raises(
        InvalidProviderResponseError,
        match="invalid candle object",
    ):
        case.service._fetch_candles(case.request)


def test_fetch_candles_rejects_duplicate_timestamps(
    retrieval_case: SimpleNamespace,
) -> None:
    """Reject multiple candles sharing the same opening timestamp."""

    case = retrieval_case

    case.provider.fetch_candles.return_value = [
        case.candles[0],
        case.candles[0],
    ]

    with pytest.raises(
        InvalidProviderResponseError,
        match="unique, chronologically ordered",
    ):
        case.service._fetch_candles(case.request)


def test_fetch_candles_rejects_incorrect_order(
    retrieval_case: SimpleNamespace,
) -> None:
    """Reject candles returned in reverse chronological order."""

    case = retrieval_case

    case.provider.fetch_candles.return_value = [
        case.candles[1],
        case.candles[0],
    ]

    with pytest.raises(
        InvalidProviderResponseError,
        match="unique, chronologically ordered",
    ):
        case.service._fetch_candles(case.request)


@pytest.mark.parametrize(
    "boundary",
    ["before_start", "at_end", "after_end"],
)
def test_fetch_candles_rejects_out_of_range_timestamp(
    retrieval_case: SimpleNamespace,
    boundary: str,
) -> None:
    """Reject candles outside the requested half-open interval."""

    case = retrieval_case

    timestamps = {
        "before_start": (case.request.start_time - timedelta(hours=1)),
        "at_end": case.request.end_time,
        "after_end": (case.request.end_time + timedelta(hours=1)),
    }

    invalid_candle = replace(
        case.candles[0],
        open_time=timestamps[boundary],
    )

    case.provider.fetch_candles.return_value = [invalid_candle]

    with pytest.raises(
        InvalidProviderResponseError,
        match="outside the requested range",
    ):
        case.service._fetch_candles(case.request)


@pytest.mark.parametrize(
    "exception_class",
    [
        ProviderTimeoutError,
        ProviderConnectionError,
        InvalidProviderResponseError,
    ],
)
def test_fetch_candles_preserves_provider_exception(
    retrieval_case: SimpleNamespace,
    exception_class: type[Exception],
) -> None:
    """Preserve provider exception classification for orchestration."""

    case = retrieval_case

    failure = exception_class("Simulated provider failure")

    case.provider.fetch_candles.side_effect = failure

    with pytest.raises(exception_class) as captured:
        case.service._fetch_candles(case.request)

    assert captured.value is failure

    # Retrieval must not introduce additional retries.
    case.provider.fetch_candles.assert_called_once_with(case.request)

    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()


def test_fetch_candles_does_not_hide_unexpected_errors(
    retrieval_case: SimpleNamespace,
) -> None:
    """Expose programming errors instead of masking them."""

    case = retrieval_case

    case.provider.fetch_candles.side_effect = NameError(
        "Unexpected implementation error"
    )

    with pytest.raises(
        NameError,
        match="Unexpected implementation error",
    ):
        case.service._fetch_candles(case.request)


# ============================================================
# Phase 4.6.6.1 — Batch normalization
# ============================================================


def test_normalize_batch_returns_candle_inputs(
    retrieval_case: SimpleNamespace,
) -> None:
    """Convert provider candles into database-ready candle inputs."""

    case = retrieval_case

    result = case.service._normalize_batch(
        case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert len(result) == len(case.candles)

    for original, normalized in zip(
        case.candles,
        result,
        strict=True,
    ):
        assert isinstance(normalized, CandleInput)

        assert normalized.series_id == 30
        assert normalized.timeframe == "H1"
        assert normalized.open_time == original.open_time

        assert normalized.open == original.open
        assert normalized.high == original.high
        assert normalized.low == original.low
        assert normalized.close == original.close
        assert normalized.volume == original.volume

        assert normalized.is_complete == original.is_complete

        # Verify the required database decimal scale.
        for value in (
            normalized.open,
            normalized.high,
            normalized.low,
            normalized.close,
            normalized.volume,
        ):
            assert value is not None
            assert value.as_tuple().exponent == -8


def test_normalize_batch_preserves_order(
    retrieval_case: SimpleNamespace,
) -> None:
    """Preserve the order of the validated provider response."""

    case = retrieval_case

    result = case.service._normalize_batch(
        case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert [candle.open_time for candle in result] == [
        candle.open_time for candle in case.candles
    ]


def test_normalize_batch_preserves_empty_collection(
    retrieval_case: SimpleNamespace,
) -> None:
    """Return an empty batch when the provider returned no candles."""

    result = retrieval_case.service._normalize_batch(
        [],
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert result == []


def test_normalize_batch_preserves_missing_volume(
    retrieval_case: SimpleNamespace,
) -> None:
    """Preserve missing volume instead of replacing it with zero."""

    case = retrieval_case

    candle = replace(
        case.candles[0],
        volume=None,
    )

    result = case.service._normalize_batch(
        [candle],
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert result[0].volume is None


def test_normalize_batch_preserves_incomplete_candle(
    retrieval_case: SimpleNamespace,
) -> None:
    """Preserve the provider's candle completeness flag."""

    case = retrieval_case

    candle = replace(
        case.candles[0],
        is_complete=False,
    )

    result = case.service._normalize_batch(
        [candle],
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert result[0].is_complete is False


def test_normalize_batch_does_not_modify_provider_candles(
    retrieval_case: SimpleNamespace,
) -> None:
    """Preserve the original provider objects during normalization."""

    case = retrieval_case

    original = case.candles.copy()

    case.service._normalize_batch(
        case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    assert case.candles == original

    assert case.candles[0].open.as_tuple().exponent == -3


def test_normalize_batch_has_no_external_side_effects(
    retrieval_case: SimpleNamespace,
) -> None:
    """Normalize candles without accessing the database or provider."""

    case = retrieval_case

    case.service._normalize_batch(
        case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()
    case.provider.fetch_candles.assert_not_called()


def test_normalize_batch_rejects_precision_loss(
    retrieval_case: SimpleNamespace,
) -> None:
    """Reject the batch when a candle requires numerical rounding."""

    case = retrieval_case

    invalid_candle = replace(
        case.candles[1],
        close=Decimal("3888.943000001"),
    )

    candles = [
        case.candles[0],
        invalid_candle,
        case.candles[2],
    ]

    with pytest.raises(CandlePrecisionLossError):
        case.service._normalize_batch(
            candles,
            series_id=30,
            timeframe=Timeframe.H1,
        )

    # Failed normalization must not initiate persistence.
    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()


def test_normalize_batch_rejects_misaligned_timestamp(
    retrieval_case: SimpleNamespace,
) -> None:
    """Reject candles that violate the requested timeframe boundary."""

    case = retrieval_case

    invalid_candle = replace(
        case.candles[1],
        open_time=(case.candles[1].open_time + timedelta(minutes=15)),
    )

    with pytest.raises(CandleTimestampAlignmentError):
        case.service._normalize_batch(
            [invalid_candle],
            series_id=30,
            timeframe=Timeframe.H1,
        )


def test_normalize_batch_rejects_volume_overflow(
    retrieval_case: SimpleNamespace,
) -> None:
    """Reject volume exceeding PostgreSQL storage capacity."""

    case = retrieval_case

    invalid_candle = replace(
        case.candles[0],
        volume=Decimal("10000000000000000"),
    )

    with pytest.raises(CandleNumericOverflowError):
        case.service._normalize_batch(
            [invalid_candle],
            series_id=30,
            timeframe=Timeframe.H1,
        )


@pytest.mark.parametrize(
    "series_id",
    [0, -1, True],
)
def test_normalize_batch_rejects_invalid_series_id(
    retrieval_case: SimpleNamespace,
    series_id: int,
) -> None:
    """Preserve existing series identifier validation."""

    case = retrieval_case

    with pytest.raises(InvalidCandleValueError):
        case.service._normalize_batch(
            case.candles,
            series_id=series_id,
            timeframe=Timeframe.H1,
        )


def test_normalize_batch_stops_after_first_failure(
    retrieval_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop processing immediately after a normalization error."""

    case = retrieval_case

    failure = CandlePrecisionLossError("Simulated normalization failure")

    # Simulate success for the first candle and failure for the second.
    normalizer = Mock(
        side_effect=[
            Mock(spec=CandleInput),
            failure,
        ]
    )

    monkeypatch.setattr(
        "app.services.market_data_ingestion_service.normalize_candle",
        normalizer,
    )

    with pytest.raises(CandlePrecisionLossError) as captured:
        case.service._normalize_batch(
            case.candles,
            series_id=30,
            timeframe=Timeframe.H1,
        )

    assert captured.value is failure

    # The third candle must never reach the normalization function.
    assert normalizer.call_count == 2

    normalizer.assert_called_with(
        case.candles[1],
        series_id=30,
        timeframe=Timeframe.H1,
    )

    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()


# ============================================================
# Phase 4.6.6.3 — Persistence outcomes and checkpoints
# ============================================================


@pytest.fixture
def persistence_case(
    retrieval_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    """Configure mocked dependencies for batch persistence."""

    service = retrieval_case.service

    request = IngestionRequest(
        market_request=retrieval_case.request,
        accept_correction=False,
    )

    # Reuse actual normalization to prepare persistence inputs.
    candles = service._normalize_batch(
        retrieval_case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    session = Mock(spec=Session)

    # Simulate the transaction context manager.
    transaction = MagicMock()
    transaction.__enter__.return_value = session
    transaction.__exit__.return_value = False

    retrieval_case.session_factory.begin.return_value = transaction

    # Simulate a newly initialized running import.
    record = Mock(spec=MarketDataImport)

    # Represent a standalone import without historical execution metadata.
    record.window_id = None
    record.attempt_number = None
    record.execution_token = None
    record.failure_code = None

    record.id = 50
    record.series_id = 30
    record.timeframe = "H1"

    record.requested_start = request.market_request.start_time
    record.requested_end = request.market_request.end_time

    record.status = "running"

    record.received_count = 0
    record.inserted_count = 0
    record.duplicate_count = 0
    record.invalid_count = 0
    record.correction_count = 0

    record.last_committed_open_time = None
    record.error_message = None

    import_repository = Mock()

    import_repository.get_by_id_for_update.return_value = record

    # Simulate repository checkpoint behavior.
    def record_checkpoint(
        target: MarketDataImport,
        *,
        last_committed_open_time: datetime,
    ) -> None:
        """Update the mocked import checkpoint."""

        target.last_committed_open_time = last_committed_open_time

    # Simulate successful import finalization.
    def mark_completed(target: MarketDataImport) -> None:
        """Transition the mocked import to completed."""

        target.status = "completed"
        target.error_message = None

    # Simulate empty-response finalization.
    def mark_partial(
        target: MarketDataImport,
        *,
        reason: str,
    ) -> None:
        """Transition the mocked import to partial."""

        target.status = "partial"
        target.error_message = reason

    import_repository.record_checkpoint.side_effect = record_checkpoint

    import_repository.mark_completed.side_effect = mark_completed

    import_repository.mark_partial.side_effect = mark_partial

    repository_constructor = Mock(return_value=import_repository)

    write_service = Mock()

    write_service.save.return_value = "inserted"

    write_service_constructor = Mock(return_value=write_service)

    # Replace dependencies where the ingestion service uses them.
    monkeypatch.setattr(
        "app.services.market_data_ingestion_service.MarketDataImportRepository",
        repository_constructor,
    )

    monkeypatch.setattr(
        "app.services.market_data_ingestion_service.MarketCandleWriteService",
        write_service_constructor,
    )

    return SimpleNamespace(
        service=service,
        request=request,
        candles=candles,
        session=session,
        session_factory=retrieval_case.session_factory,
        transaction=transaction,
        provider=retrieval_case.provider,
        record=record,
        import_repository=import_repository,
        repository_constructor=repository_constructor,
        write_service=write_service,
        write_service_constructor=write_service_constructor,
    )


def test_validate_persistence_import_accepts_running_record(
    persistence_case: SimpleNamespace,
) -> None:
    """Accept a valid running import without previous progress."""

    case = persistence_case

    result = case.service._validate_persistence_import(
        case.record,
        series_id=30,
        request=case.request,
    )

    assert result is case.record


def test_validate_persistence_import_rejects_missing_record(
    persistence_case: SimpleNamespace,
) -> None:
    """Reject persistence when the import does not exist."""

    case = persistence_case

    with pytest.raises(
        ImportLifecycleError,
        match="Import record does not exist",
    ):
        case.service._validate_persistence_import(
            None,
            series_id=30,
            request=case.request,
        )


@pytest.mark.parametrize(
    "status",
    ["pending", "completed", "partial", "failed"],
)
def test_validate_persistence_import_rejects_nonrunning_status(
    persistence_case: SimpleNamespace,
    status: str,
) -> None:
    """Prevent persistence against nonrunning imports."""

    case = persistence_case
    case.record.status = status

    with pytest.raises(
        ImportLifecycleError,
        match="Only running imports",
    ):
        case.service._validate_persistence_import(
            case.record,
            series_id=30,
            request=case.request,
        )


@pytest.mark.parametrize(
    "field",
    [
        "series_id",
        "timeframe",
        "requested_start",
        "requested_end",
    ],
)
def test_validate_persistence_import_rejects_identity_mismatch(
    persistence_case: SimpleNamespace,
    field: str,
) -> None:
    """Reject imports that do not match the ingestion request."""

    case = persistence_case

    invalid_values = {
        "series_id": 999,
        "timeframe": "M5",
        "requested_start": (case.record.requested_start + timedelta(hours=1)),
        "requested_end": (case.record.requested_end + timedelta(hours=1)),
    }

    setattr(
        case.record,
        field,
        invalid_values[field],
    )

    with pytest.raises(
        ImportLifecycleError,
        match="does not match",
    ):
        case.service._validate_persistence_import(
            case.record,
            series_id=30,
            request=case.request,
        )


@pytest.mark.parametrize(
    "field",
    [
        "received_count",
        "inserted_count",
        "duplicate_count",
        "invalid_count",
        "correction_count",
        "last_committed_open_time",
    ],
)
def test_validate_persistence_import_rejects_previous_progress(
    persistence_case: SimpleNamespace,
    field: str,
) -> None:
    """Reject previously processed imports in single-batch mode."""

    case = persistence_case

    value = case.candles[0].open_time if field == "last_committed_open_time" else 1

    setattr(case.record, field, value)

    with pytest.raises(
        ImportLifecycleError,
        match="already contains processing progress",
    ):
        case.service._validate_persistence_import(
            case.record,
            series_id=30,
            request=case.request,
        )


def test_write_batch_counts_all_outcomes(
    persistence_case: SimpleNamespace,
) -> None:
    """Aggregate inserted, unchanged and corrected outcomes."""

    case = persistence_case

    case.write_service.save.side_effect = [
        "inserted",
        "unchanged",
        "corrected",
    ]

    result = case.service._write_batch(
        case.session,
        case.candles,
        import_id=50,
        accept_correction=True,
    )

    assert result == (1, 1, 1)

    case.write_service_constructor.assert_called_once_with(case.session)

    assert case.write_service.save.call_count == 3


@pytest.mark.parametrize(
    "accept_correction",
    [True, False],
)
def test_write_batch_preserves_correction_permission(
    persistence_case: SimpleNamespace,
    accept_correction: bool,
) -> None:
    """Forward correction permission to every candle write."""

    case = persistence_case

    case.service._write_batch(
        case.session,
        case.candles,
        import_id=50,
        accept_correction=accept_correction,
    )

    for candle, call in zip(
        case.candles,
        case.write_service.save.call_args_list,
        strict=True,
    ):
        assert call.kwargs == {
            "candle": candle,
            "import_id": 50,
            "accept_correction": accept_correction,
        }


def test_write_batch_rejects_unknown_outcome(
    persistence_case: SimpleNamespace,
) -> None:
    """Reject unexpected candle write results."""

    case = persistence_case

    case.write_service.save.return_value = "unknown"

    with pytest.raises(
        MarketDataIngestionError,
        match="Unexpected candle write outcome",
    ):
        case.service._write_batch(
            case.session,
            case.candles,
            import_id=50,
            accept_correction=False,
        )

    case.write_service.save.assert_called_once()


def test_write_batch_stops_after_write_failure(
    persistence_case: SimpleNamespace,
) -> None:
    """Preserve write exceptions and stop subsequent processing."""

    case = persistence_case

    failure = HistoricalCorrectionRequiredError("Explicit correction required")

    case.write_service.save.side_effect = [
        "inserted",
        failure,
    ]

    with pytest.raises(HistoricalCorrectionRequiredError) as captured:
        case.service._write_batch(
            case.session,
            case.candles,
            import_id=50,
            accept_correction=False,
        )

    assert captured.value is failure

    # The third candle must not be processed.
    assert case.write_service.save.call_count == 2


def test_write_batch_does_not_manage_transaction(
    persistence_case: SimpleNamespace,
) -> None:
    """Leave transaction ownership with the persistence orchestrator."""

    case = persistence_case

    case.service._write_batch(
        case.session,
        case.candles,
        import_id=50,
        accept_correction=False,
    )

    case.session_factory.begin.assert_not_called()
    case.session.commit.assert_not_called()
    case.session.rollback.assert_not_called()
    case.session.close.assert_not_called()


def test_persist_batch_completes_successful_import(
    persistence_case: SimpleNamespace,
) -> None:
    """Finalize successful processing with accurate counters."""

    case = persistence_case

    case.write_service.save.side_effect = [
        "inserted",
        "unchanged",
        "corrected",
    ]

    request = replace(
        case.request,
        accept_correction=True,
    )

    result = case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=request,
    )

    assert result.import_id == 50
    assert result.series_id == 30
    assert result.status == ImportStatus.COMPLETED

    assert result.received_count == 3
    assert result.inserted_count == 1
    assert result.duplicate_count == 1
    assert result.correction_count == 1
    assert result.invalid_count == 0

    assert result.processed_count == 3
    assert result.unprocessed_count == 0
    assert result.error_message is None

    assert result.last_committed_open_time == case.candles[-1].open_time

    case.import_repository.mark_completed.assert_called_once_with(case.record)

    case.import_repository.mark_partial.assert_not_called()


def test_persist_batch_locks_import_record(
    persistence_case: SimpleNamespace,
) -> None:
    """Acquire the import row through the locking repository method."""

    case = persistence_case

    case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    case.import_repository.get_by_id_for_update.assert_called_once_with(50)

    case.import_repository.get_by_id.assert_not_called()


def test_persist_batch_finalizes_empty_response_as_partial(
    persistence_case: SimpleNamespace,
) -> None:
    """Preserve uncertainty when the provider returns no candles."""

    case = persistence_case

    result = case.service._persist_batch(
        [],
        import_id=50,
        series_id=30,
        request=case.request,
    )

    assert result.status == ImportStatus.PARTIAL

    assert result.received_count == 0
    assert result.processed_count == 0
    assert result.last_committed_open_time is None
    assert result.error_message is not None

    case.write_service_constructor.assert_not_called()

    case.import_repository.record_checkpoint.assert_not_called()
    case.import_repository.mark_completed.assert_not_called()
    case.import_repository.mark_partial.assert_called_once()


def test_persist_batch_flushes_counters_before_checkpoint(
    persistence_case: SimpleNamespace,
) -> None:
    """Flush pending counter changes before repository refresh."""

    case = persistence_case

    tracker = Mock()

    tracker.attach_mock(
        case.session.flush,
        "flush",
    )

    tracker.attach_mock(
        case.import_repository.record_checkpoint,
        "checkpoint",
    )

    tracker.attach_mock(
        case.import_repository.mark_completed,
        "complete",
    )

    case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    operations = [call[0] for call in tracker.mock_calls]

    assert operations == [
        "flush",
        "checkpoint",
        "complete",
    ]


def test_persist_batch_checkpoints_duplicate_only_batch(
    persistence_case: SimpleNamespace,
) -> None:
    """Advance the checkpoint even when all candles already exist."""

    case = persistence_case

    case.write_service.save.return_value = "unchanged"

    result = case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    assert result.status == ImportStatus.COMPLETED

    assert result.inserted_count == 0
    assert result.duplicate_count == 3
    assert result.processed_count == 3

    assert result.last_committed_open_time == case.candles[-1].open_time


def test_persist_batch_owns_transaction(
    persistence_case: SimpleNamespace,
) -> None:
    """Use the session factory transaction context manager."""

    case = persistence_case

    case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    case.session_factory.begin.assert_called_once_with()

    case.transaction.__enter__.assert_called_once()

    case.transaction.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )

    case.session.commit.assert_not_called()
    case.session.rollback.assert_not_called()
    case.session.close.assert_not_called()


def test_persist_batch_does_not_fetch_provider_data(
    persistence_case: SimpleNamespace,
) -> None:
    """Keep external network operations outside persistence."""

    case = persistence_case

    case.service._persist_batch(
        case.candles,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    case.provider.fetch_candles.assert_not_called()


def test_persist_batch_rejects_invalid_import_before_writing(
    persistence_case: SimpleNamespace,
) -> None:
    """Prevent candle writes when import validation fails."""

    case = persistence_case
    case.record.status = "completed"

    with pytest.raises(ImportLifecycleError):
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    case.write_service_constructor.assert_not_called()

    case.import_repository.record_checkpoint.assert_not_called()
    case.import_repository.mark_completed.assert_not_called()


@pytest.mark.parametrize(
    "order",
    ["reversed", "duplicate"],
)
def test_persist_batch_rejects_invalid_order(
    persistence_case: SimpleNamespace,
    order: str,
) -> None:
    """Reject unordered or duplicated normalized timestamps."""

    case = persistence_case

    candles = (
        list(reversed(case.candles))
        if order == "reversed"
        else [case.candles[0], case.candles[0]]
    )

    with pytest.raises(
        MarketDataIngestionError,
        match="strictly ordered",
    ):
        case.service._persist_batch(
            candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    case.write_service_constructor.assert_not_called()


def test_persist_batch_propagates_write_failure(
    persistence_case: SimpleNamespace,
) -> None:
    """Propagate write errors without finalizing a successful import."""

    case = persistence_case

    case.write_service.save.side_effect = [
        "inserted",
        HistoricalCorrectionRequiredError("Correction required"),
    ]

    with pytest.raises(HistoricalCorrectionRequiredError):
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    case.import_repository.record_checkpoint.assert_not_called()
    case.import_repository.mark_completed.assert_not_called()

    assert (
        case.transaction.__exit__.call_args.args[0] is HistoricalCorrectionRequiredError
    )


def test_persist_batch_propagates_checkpoint_failure(
    persistence_case: SimpleNamespace,
) -> None:
    """Prevent successful finalization when checkpoint recording fails."""

    case = persistence_case

    case.import_repository.record_checkpoint.side_effect = RuntimeError(
        "Checkpoint failed"
    )

    with pytest.raises(
        RuntimeError,
        match="Checkpoint failed",
    ):
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    case.import_repository.mark_completed.assert_not_called()


def test_persist_batch_propagates_finalization_failure(
    persistence_case: SimpleNamespace,
) -> None:
    """Propagate finalization errors to the transaction manager."""

    case = persistence_case

    case.import_repository.mark_completed.side_effect = RuntimeError(
        "Finalization failed"
    )

    with pytest.raises(
        RuntimeError,
        match="Finalization failed",
    ):
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    assert case.transaction.__exit__.call_args.args[0] is RuntimeError


def test_persist_batch_propagates_commit_failure(
    persistence_case: SimpleNamespace,
) -> None:
    """Never return a successful result when transaction exit fails."""

    case = persistence_case

    case.transaction.__exit__.side_effect = RuntimeError("Commit failed")

    with pytest.raises(
        RuntimeError,
        match="Commit failed",
    ):
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )


# ============================================================
# Phase 4.6.7.2 — Transactional failure finalization
# ============================================================


@pytest.fixture
def failure_case(
    persistence_case: SimpleNamespace,
) -> SimpleNamespace:
    """Configure the existing fixture for failure finalization."""

    case = persistence_case

    def mark_failed(
        record: MarketDataImport,
        *,
        error_message: str,
    ) -> None:
        """Simulate the repository's failed lifecycle transition."""

        record.status = "failed"
        record.error_message = error_message.strip()

    case.import_repository.mark_failed.side_effect = mark_failed

    return case


@pytest.mark.parametrize(
    ("received_count", "invalid_count"),
    [
        (0, 0),
        (100, 1),
        (100, 0),
    ],
)
def test_finalize_failed_import_records_failure(
    failure_case: SimpleNamespace,
    received_count: int,
    invalid_count: int,
) -> None:
    """Record accurate failure counters without committed processing."""

    case = failure_case

    result = case.service._finalize_failed_import(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=received_count,
        invalid_count=invalid_count,
        error_message="Simulated ingestion failure",
    )

    assert result.status == ImportStatus.FAILED
    assert result.received_count == received_count
    assert result.invalid_count == invalid_count

    assert result.inserted_count == 0
    assert result.duplicate_count == 0
    assert result.correction_count == 0
    assert result.processed_count == 0

    assert result.unprocessed_count == received_count - invalid_count

    assert result.last_committed_open_time is None
    assert result.error_message == "Simulated ingestion failure"

    assert case.record.status == "failed"
    assert case.record.received_count == received_count
    assert case.record.invalid_count == invalid_count

    case.import_repository.get_by_id_for_update.assert_called_once_with(50)

    case.import_repository.mark_failed.assert_called_once_with(
        case.record,
        error_message="Simulated ingestion failure",
    )

    # Failure finalization must never write market candles.
    case.write_service_constructor.assert_not_called()
    case.provider.fetch_candles.assert_not_called()


def test_finalize_failed_import_owns_transaction(
    failure_case: SimpleNamespace,
) -> None:
    """Use an independent transaction for failure metadata."""

    case = failure_case

    case.service._finalize_failed_import(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        invalid_count=1,
        error_message="Normalization failed",
    )

    case.session_factory.begin.assert_called_once_with()

    case.transaction.__enter__.assert_called_once()

    case.transaction.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )

    case.session.commit.assert_not_called()
    case.session.rollback.assert_not_called()
    case.session.close.assert_not_called()


def test_finalize_failed_import_flushes_before_transition(
    failure_case: SimpleNamespace,
) -> None:
    """Flush counters before the repository refreshes the import."""

    case = failure_case

    tracker = Mock()

    tracker.attach_mock(
        case.session.flush,
        "flush",
    )

    tracker.attach_mock(
        case.import_repository.mark_failed,
        "fail",
    )

    case.service._finalize_failed_import(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        invalid_count=1,
        error_message="Normalization failed",
    )

    assert [call[0] for call in tracker.mock_calls] == [
        "flush",
        "fail",
    ]


@pytest.mark.parametrize(
    "status",
    ["pending", "completed", "partial", "failed"],
)
def test_finalize_failed_import_rejects_nonrunning_status(
    failure_case: SimpleNamespace,
    status: str,
) -> None:
    """Prevent failure finalization against nonrunning imports."""

    case = failure_case
    case.record.status = status

    with pytest.raises(
        ImportLifecycleError,
        match="Only running imports",
    ):
        case.service._finalize_failed_import(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            invalid_count=1,
            error_message="Ingestion failed",
        )

    assert case.record.status == status

    case.session.flush.assert_not_called()
    case.import_repository.mark_failed.assert_not_called()


def test_finalize_failed_import_rejects_missing_import(
    failure_case: SimpleNamespace,
) -> None:
    """Reject failure finalization for nonexistent imports."""

    case = failure_case

    case.import_repository.get_by_id_for_update.return_value = None

    with pytest.raises(
        ImportLifecycleError,
        match="Import record does not exist",
    ):
        case.service._finalize_failed_import(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=0,
            invalid_count=0,
            error_message="Provider failed",
        )

    case.import_repository.mark_failed.assert_not_called()


@pytest.mark.parametrize(
    ("received_count", "invalid_count", "error_message"),
    [
        (-1, 0, "Provider failed"),
        (3, -1, "Normalization failed"),
        (3, 4, "Normalization failed"),
        (3, 1, ""),
        (3, 1, "   "),
    ],
)
def test_finalize_failed_import_rejects_invalid_metadata(
    failure_case: SimpleNamespace,
    received_count: int,
    invalid_count: int,
    error_message: str,
) -> None:
    """Reject invalid failure metadata before opening a transaction."""

    case = failure_case

    with pytest.raises(ValueError):
        case.service._finalize_failed_import(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=received_count,
            invalid_count=invalid_count,
            error_message=error_message,
        )

    case.session_factory.begin.assert_not_called()
    case.import_repository.mark_failed.assert_not_called()


def test_finalize_failed_import_propagates_repository_failure(
    failure_case: SimpleNamespace,
) -> None:
    """Preserve errors raised while recording failure metadata."""

    case = failure_case

    failure = RuntimeError("Failure finalization unavailable")

    case.import_repository.mark_failed.side_effect = failure

    with pytest.raises(RuntimeError) as captured:
        case.service._finalize_failed_import(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            invalid_count=1,
            error_message="Normalization failed",
        )

    assert captured.value is failure

    assert case.transaction.__exit__.call_args.args[0] is RuntimeError


def test_finalize_failed_import_propagates_commit_failure(
    failure_case: SimpleNamespace,
) -> None:
    """Never return a failed result when its commit is unconfirmed."""

    case = failure_case

    failure = RuntimeError("Failure metadata commit unavailable")

    case.transaction.__exit__.side_effect = failure

    with pytest.raises(RuntimeError) as captured:
        case.service._finalize_failed_import(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            invalid_count=1,
            error_message="Normalization failed",
        )

    assert captured.value is failure


# ============================================================
# Phase 4.6.7.3 — Public ingestion orchestration
# ============================================================


@pytest.fixture
def orchestration_case(
    retrieval_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> SimpleNamespace:
    """Configure mocked stages for public ingestion tests."""

    case = retrieval_case

    request = IngestionRequest(
        market_request=case.request,
    )

    normalized = case.service._normalize_batch(
        case.candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    completed_result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.COMPLETED,
        received_count=3,
        inserted_count=3,
        last_committed_open_time=normalized[-1].open_time,
    )

    initialize = Mock(return_value=(50, 30))
    fetch = Mock(return_value=case.candles)
    normalize = Mock(return_value=normalized)
    persist = Mock(return_value=completed_result)

    def finalize_failure(
        *,
        import_id: int,
        series_id: int,
        request: IngestionRequest,
        received_count: int,
        invalid_count: int,
        error_message: str,
    ) -> IngestionResult:
        """Simulate successful failure metadata finalization."""

        return IngestionResult(
            import_id=import_id,
            series_id=series_id,
            status=ImportStatus.FAILED,
            received_count=received_count,
            invalid_count=invalid_count,
            error_message=error_message,
        )

    finalize = Mock(side_effect=finalize_failure)

    # Track the order of internal ingestion stages.
    tracker = Mock()

    dependencies = {
        "_initialize_import": initialize,
        "_fetch_candles": fetch,
        "_normalize_batch": normalize,
        "_persist_batch": persist,
        "_finalize_failed_import": finalize,
    }

    for name, dependency in dependencies.items():
        monkeypatch.setattr(
            case.service,
            name,
            dependency,
        )

        tracker.attach_mock(
            dependency,
            name,
        )

    return SimpleNamespace(
        service=case.service,
        request=request,
        provider_candles=case.candles,
        normalized=normalized,
        completed_result=completed_result,
        initialize=initialize,
        fetch=fetch,
        normalize=normalize,
        persist=persist,
        finalize=finalize,
        tracker=tracker,
    )


def test_ingest_executes_complete_workflow(
    orchestration_case: SimpleNamespace,
) -> None:
    """Execute ingestion stages in their required order."""

    case = orchestration_case

    result = case.service.ingest(case.request)

    assert result is case.completed_result

    assert [call[0] for call in case.tracker.mock_calls] == [
        "_initialize_import",
        "_fetch_candles",
        "_normalize_batch",
        "_persist_batch",
    ]

    case.initialize.assert_called_once_with(case.request)

    case.fetch.assert_called_once_with(case.request.market_request)

    case.normalize.assert_called_once_with(
        case.provider_candles,
        series_id=30,
        timeframe=Timeframe.H1,
    )

    case.persist.assert_called_once_with(
        case.normalized,
        import_id=50,
        series_id=30,
        request=case.request,
    )

    case.finalize.assert_not_called()


def test_ingest_preserves_empty_response(
    orchestration_case: SimpleNamespace,
) -> None:
    """Delegate empty response classification to persistence."""

    case = orchestration_case

    case.fetch.return_value = []
    case.normalize.return_value = []

    partial_result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.PARTIAL,
        error_message="Historical coverage unconfirmed",
    )

    case.persist.return_value = partial_result

    result = case.service.ingest(case.request)

    assert result is partial_result

    case.normalize.assert_called_once_with(
        [],
        series_id=30,
        timeframe=Timeframe.H1,
    )

    case.persist.assert_called_once_with(
        [],
        import_id=50,
        series_id=30,
        request=case.request,
    )

    case.finalize.assert_not_called()


def test_ingest_preserves_correction_permission(
    orchestration_case: SimpleNamespace,
) -> None:
    """Pass the original correction permission to persistence."""

    case = orchestration_case

    request = replace(
        case.request,
        accept_correction=True,
    )

    case.service.ingest(request)

    case.persist.assert_called_once_with(
        case.normalized,
        import_id=50,
        series_id=30,
        request=request,
    )


def test_ingest_rejects_invalid_request(
    orchestration_case: SimpleNamespace,
) -> None:
    """Reject invalid public input before performing any operation."""

    case = orchestration_case

    with pytest.raises(
        TypeError,
        match="request must be an IngestionRequest",
    ):
        case.service.ingest(None)

    assert case.tracker.mock_calls == []


def test_ingest_propagates_initialization_failure(
    orchestration_case: SimpleNamespace,
) -> None:
    """Preserve initialization errors without creating failure metadata."""

    case = orchestration_case

    failure = InstrumentNotFoundError("Instrument is not registered")

    case.initialize.side_effect = failure

    with pytest.raises(InstrumentNotFoundError) as captured:
        case.service.ingest(case.request)

    assert captured.value is failure

    case.fetch.assert_not_called()
    case.normalize.assert_not_called()
    case.persist.assert_not_called()
    case.finalize.assert_not_called()


@pytest.mark.parametrize(
    "error_class",
    [
        ProviderTimeoutError,
        ProviderConnectionError,
        InvalidProviderResponseError,
    ],
)
def test_ingest_records_known_provider_failure(
    orchestration_case: SimpleNamespace,
    error_class: type[Exception],
) -> None:
    """Finalize known retrieval failures without processing candles."""

    case = orchestration_case

    case.fetch.side_effect = error_class("Provider retrieval failed")

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 0
    assert result.invalid_count == 0
    assert result.processed_count == 0

    case.finalize.assert_called_once_with(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=0,
        invalid_count=0,
        error_message=(f"{error_class.__name__}: Provider retrieval failed"),
    )

    case.normalize.assert_not_called()
    case.persist.assert_not_called()


@pytest.mark.parametrize(
    "error_class",
    [
        CandlePrecisionLossError,
        CandleNumericOverflowError,
        CandleTimestampAlignmentError,
    ],
)
def test_ingest_records_normalization_failure(
    orchestration_case: SimpleNamespace,
    error_class: type[Exception],
) -> None:
    """Record fail-fast normalization errors without persistence."""

    case = orchestration_case

    case.normalize.side_effect = error_class("Candle normalization failed")

    result = case.service.ingest(case.request)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 3
    assert result.invalid_count == 1

    assert result.processed_count == 0
    assert result.unprocessed_count == 2

    case.persist.assert_not_called()

    case.finalize.assert_called_once_with(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        invalid_count=1,
        error_message=(f"{error_class.__name__}: Candle normalization failed"),
    )


@pytest.mark.parametrize(
    "stage",
    ["fetch", "normalize"],
)
def test_ingest_does_not_hide_programming_errors(
    orchestration_case: SimpleNamespace,
    stage: str,
) -> None:
    """Preserve unexpected programming errors."""

    case = orchestration_case

    failure = NameError("Unexpected implementation defect")

    dependency = getattr(case, stage)
    dependency.side_effect = failure

    with pytest.raises(NameError) as captured:
        case.service.ingest(case.request)

    assert captured.value is failure

    case.persist.assert_not_called()
    case.finalize.assert_not_called()


def test_ingest_propagates_unreconciled_persistence_failure(
    orchestration_case: SimpleNamespace,
) -> None:
    """Avoid declaring failure before determining transaction outcome."""

    case = orchestration_case

    failure = RuntimeError("Persistence outcome unavailable")

    case.persist.side_effect = failure

    with pytest.raises(RuntimeError) as captured:
        case.service.ingest(case.request)

    assert captured.value is failure

    case.finalize.assert_not_called()


def test_ingest_exposes_failure_finalization_error(
    orchestration_case: SimpleNamespace,
) -> None:
    """Expose failure metadata uncertainty when finalization fails."""

    case = orchestration_case

    case.fetch.side_effect = ProviderTimeoutError("Provider timed out")

    finalization_failure = RuntimeError("Database unavailable")

    case.finalize.side_effect = finalization_failure

    with pytest.raises(
        ImportFinalizationError,
        match="import 50",
    ) as captured:
        case.service.ingest(case.request)

    # Preserve the finalization exception for debugging.
    assert captured.value.__cause__ is finalization_failure

    assert "ProviderTimeoutError" in str(captured.value)

    case.normalize.assert_not_called()
    case.persist.assert_not_called()


def test_format_failure_message_handles_empty_message(
    orchestration_case: SimpleNamespace,
) -> None:
    """Preserve exception classification without a diagnostic message."""

    case = orchestration_case

    result = case.service._format_failure_message(ProviderTimeoutError())

    assert result == "ProviderTimeoutError"


# ============================================================
# Phase 4.6.7.4.2 — Locked transaction reconciliation
# ============================================================


@pytest.mark.parametrize(
    "status",
    ["completed", "partial"],
)
def test_reconcile_recovers_committed_result(
    failure_case: SimpleNamespace,
    status: str,
) -> None:
    """Recover a terminal result that matches the intended commit."""

    case = failure_case
    record = case.record

    record.status = status

    if status == "completed":
        record.received_count = 3
        record.inserted_count = 3
        record.last_committed_open_time = case.candles[-1].open_time

    else:
        record.error_message = "Historical coverage unconfirmed"

    expected = case.service._build_ingestion_result(record)

    result = case.service._reconcile_persistence_outcome(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=expected.received_count,
        error=RuntimeError("Commit confirmation lost"),
        expected_result=expected,
    )

    assert result == expected

    case.import_repository.get_by_id_for_update.assert_called_once_with(50)

    case.import_repository.mark_failed.assert_not_called()
    case.session.flush.assert_not_called()
    case.write_service_constructor.assert_not_called()

    case.transaction.__exit__.assert_called_once_with(
        None,
        None,
        None,
    )


def test_reconcile_finalizes_rolled_back_import(
    failure_case: SimpleNamespace,
) -> None:
    """Finalize a running import with no committed processing."""

    case = failure_case

    result = case.service._reconcile_persistence_outcome(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        error=RuntimeError("Persistence failed"),
    )

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 3
    assert result.processed_count == 0
    assert result.invalid_count == 0
    assert result.unprocessed_count == 3

    assert result.last_committed_open_time is None

    assert case.record.status == "failed"
    assert case.record.received_count == 3

    # Verify that the entire operation uses one transaction.
    case.session_factory.begin.assert_called_once_with()

    case.import_repository.get_by_id_for_update.assert_called_once_with(50)

    case.import_repository.mark_failed.assert_called_once()

    case.write_service_constructor.assert_not_called()
    case.provider.fetch_candles.assert_not_called()


@pytest.mark.parametrize(
    "scenario",
    [
        "missing",
        "wrong_series",
        "wrong_timeframe",
        "wrong_start",
        "wrong_end",
        "pending",
        "failed",
        "existing_progress",
    ],
)
def test_reconcile_rejects_inconsistent_import(
    failure_case: SimpleNamespace,
    scenario: str,
) -> None:
    """Reject invalid identities, lifecycle states and prior progress."""

    case = failure_case

    if scenario == "missing":
        case.import_repository.get_by_id_for_update.return_value = None

    elif scenario == "wrong_series":
        case.record.series_id = 999

    elif scenario == "wrong_timeframe":
        case.record.timeframe = "M15"

    elif scenario == "wrong_start":
        case.record.requested_start += timedelta(hours=1)

    elif scenario == "wrong_end":
        case.record.requested_end += timedelta(hours=1)

    elif scenario == "pending":
        case.record.status = "pending"

    elif scenario == "failed":
        case.record.status = "failed"

    elif scenario == "existing_progress":
        case.record.received_count = 1

    with pytest.raises(ImportFinalizationError):
        case.service._reconcile_persistence_outcome(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            error=RuntimeError("Persistence failed"),
        )

    # Invalid records must never be modified.
    case.import_repository.mark_failed.assert_not_called()
    case.session.flush.assert_not_called()


@pytest.mark.parametrize(
    "provide_expected_result",
    [True, False],
)
def test_reconcile_rejects_unconfirmed_terminal_result(
    failure_case: SimpleNamespace,
    provide_expected_result: bool,
) -> None:
    """Reject terminal records without matching expected evidence."""

    case = failure_case

    case.record.status = "completed"
    case.record.received_count = 3
    case.record.inserted_count = 3

    case.record.last_committed_open_time = case.candles[-1].open_time

    expected = None

    if provide_expected_result:
        # Construct a valid but different expected result.
        expected = IngestionResult(
            import_id=50,
            series_id=30,
            status=ImportStatus.COMPLETED,
            received_count=3,
            inserted_count=2,
            duplicate_count=1,
            last_committed_open_time=(case.candles[-1].open_time),
        )

    with pytest.raises(
        ImportFinalizationError,
        match="terminal result mismatch",
    ):
        case.service._reconcile_persistence_outcome(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            error=RuntimeError("Commit confirmation lost"),
            expected_result=expected,
        )

    assert case.record.status == "completed"

    case.import_repository.mark_failed.assert_not_called()
    case.session.flush.assert_not_called()


def test_reconcile_exposes_database_unavailability(
    failure_case: SimpleNamespace,
) -> None:
    """Expose uncertainty when PostgreSQL cannot be inspected."""

    case = failure_case

    database_error = OperationalError(
        None,
        None,
        RuntimeError("Database unavailable"),
    )

    case.import_repository.get_by_id_for_update.side_effect = database_error

    with pytest.raises(
        ImportFinalizationError,
        match="Could not reconcile persistence outcome",
    ) as captured:
        case.service._reconcile_persistence_outcome(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            error=RuntimeError("Persistence failed"),
        )

    assert captured.value.__cause__ is database_error

    case.import_repository.mark_failed.assert_not_called()


def test_reconcile_exposes_commit_failure(
    failure_case: SimpleNamespace,
) -> None:
    """Never return a terminal result if reconciliation commit fails."""

    case = failure_case

    database_error = OperationalError(
        None,
        None,
        RuntimeError("Commit unavailable"),
    )

    case.transaction.__exit__.side_effect = database_error

    with pytest.raises(ImportFinalizationError) as captured:
        case.service._reconcile_persistence_outcome(
            import_id=50,
            series_id=30,
            request=case.request,
            received_count=3,
            error=RuntimeError("Persistence failed"),
        )

    assert captured.value.__cause__ is database_error


# ============================================================
# Phase 4.6.7.4.3 — Persistence reconciliation orchestration
# ============================================================


@pytest.mark.parametrize(
    "empty_batch",
    [False, True],
)
def test_persist_batch_preserves_uncertain_commit_result(
    persistence_case: SimpleNamespace,
    empty_batch: bool,
) -> None:
    """Preserve the prepared terminal result when transaction exit fails."""

    case = persistence_case

    candles = [] if empty_batch else case.candles

    database_error = OperationalError(
        None,
        None,
        RuntimeError("Commit confirmation lost"),
    )

    # Fail when the transaction context exits.
    case.transaction.__exit__.side_effect = database_error

    with pytest.raises(
        PersistenceCommitUncertainError,
    ) as captured:
        case.service._persist_batch(
            candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    expected = captured.value.expected_result

    assert captured.value.__cause__ is database_error

    assert expected.import_id == 50
    assert expected.series_id == 30

    if empty_batch:
        assert expected.status == ImportStatus.PARTIAL
        assert expected.received_count == 0
        assert expected.last_committed_open_time is None

    else:
        assert expected.status == ImportStatus.COMPLETED
        assert expected.received_count == 3
        assert expected.inserted_count == 3

        assert expected.last_committed_open_time == case.candles[-1].open_time


def test_persist_batch_preserves_pre_result_database_error(
    persistence_case: SimpleNamespace,
) -> None:
    """Propagate database errors when no terminal result was prepared."""

    case = persistence_case

    database_error = OperationalError(
        None,
        None,
        RuntimeError("Database write failed"),
    )

    case.write_service.save.side_effect = database_error

    with pytest.raises(OperationalError) as captured:
        case.service._persist_batch(
            case.candles,
            import_id=50,
            series_id=30,
            request=case.request,
        )

    assert captured.value is database_error

    case.import_repository.mark_completed.assert_not_called()


def test_ingest_reconciles_uncertain_commit(
    orchestration_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pass the intended commit result into reconciliation."""

    case = orchestration_case

    failure = PersistenceCommitUncertainError(
        expected_result=case.completed_result,
    )

    case.persist.side_effect = failure

    reconcile = Mock(
        return_value=case.completed_result,
    )

    monkeypatch.setattr(
        case.service,
        "_reconcile_persistence_outcome",
        reconcile,
    )

    result = case.service.ingest(case.request)

    assert result is case.completed_result

    reconcile.assert_called_once_with(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        error=failure,
        expected_result=case.completed_result,
    )

    case.finalize.assert_not_called()

    # Do not automatically repeat persistence.
    case.persist.assert_called_once()


@pytest.mark.parametrize(
    "error_class",
    [
        OperationalError,
        InterfaceError,
        IntegrityError,
        HistoricalCorrectionRequiredError,
    ],
)
def test_ingest_reconciles_known_persistence_failure(
    orchestration_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    error_class: type[Exception],
) -> None:
    """Reconcile known persistence errors without assuming rollback."""

    case = orchestration_case

    if error_class is HistoricalCorrectionRequiredError:
        failure = error_class("Historical correction requires authorization")

    else:
        failure = error_class(
            None,
            None,
            RuntimeError("Persistence failed"),
        )

    case.persist.side_effect = failure

    failed_result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.FAILED,
        received_count=3,
        error_message="Market data persistence failed",
    )

    reconcile = Mock(
        return_value=failed_result,
    )

    monkeypatch.setattr(
        case.service,
        "_reconcile_persistence_outcome",
        reconcile,
    )

    result = case.service.ingest(case.request)

    assert result is failed_result

    reconcile.assert_called_once_with(
        import_id=50,
        series_id=30,
        request=case.request,
        received_count=3,
        error=failure,
    )

    case.finalize.assert_not_called()
    case.persist.assert_called_once()


@pytest.mark.parametrize(
    "error_class",
    [
        NameError,
        TypeError,
        RuntimeError,
        ImportLifecycleError,
    ],
)
def test_ingest_does_not_reconcile_unexpected_errors(
    orchestration_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    error_class: type[Exception],
) -> None:
    """Preserve programming errors and lifecycle violations."""

    case = orchestration_case

    failure = error_class("Unexpected persistence error")

    case.persist.side_effect = failure

    reconcile = Mock()

    monkeypatch.setattr(
        case.service,
        "_reconcile_persistence_outcome",
        reconcile,
    )

    with pytest.raises(error_class) as captured:
        case.service.ingest(case.request)

    assert captured.value is failure

    reconcile.assert_not_called()
    case.finalize.assert_not_called()


def test_ingest_propagates_reconciliation_failure(
    orchestration_case: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expose unresolved transaction uncertainty to the caller."""

    case = orchestration_case

    case.persist.side_effect = PersistenceCommitUncertainError(
        expected_result=case.completed_result,
    )

    failure = ImportFinalizationError(
        "Could not reconcile persistence outcome for import 50"
    )

    reconcile = Mock(side_effect=failure)

    monkeypatch.setattr(
        case.service,
        "_reconcile_persistence_outcome",
        reconcile,
    )

    with pytest.raises(
        ImportFinalizationError,
    ) as captured:
        case.service.ingest(case.request)

    assert captured.value is failure

    # Never attempt blind failure finalization.
    case.finalize.assert_not_called()

    # Never retry an unresolved persistence operation.
    case.persist.assert_called_once()


# ============================================================
# Phase 4.6.7.4.1 — Persisted result reconstruction
# ============================================================


def test_build_ingestion_result_reconstructs_completed_import(
    persistence_case: SimpleNamespace,
) -> None:
    """Reconstruct all counters and metadata from a completed import."""

    case = persistence_case
    record = case.record

    record.status = "completed"
    record.received_count = 3
    record.inserted_count = 1
    record.duplicate_count = 1
    record.correction_count = 1
    record.invalid_count = 0

    record.last_committed_open_time = case.candles[-1].open_time

    result = case.service._build_ingestion_result(record)

    assert isinstance(result, IngestionResult)

    assert result.import_id == 50
    assert result.series_id == 30
    assert result.status == ImportStatus.COMPLETED

    assert result.received_count == 3
    assert result.inserted_count == 1
    assert result.duplicate_count == 1
    assert result.correction_count == 1
    assert result.invalid_count == 0

    assert result.processed_count == 3
    assert result.unprocessed_count == 0
    assert result.error_message is None

    assert result.last_committed_open_time == case.candles[-1].open_time


def test_build_ingestion_result_reconstructs_partial_import(
    persistence_case: SimpleNamespace,
) -> None:
    """Preserve an empty partial import and its diagnostic message."""

    case = persistence_case
    record = case.record

    record.status = "partial"
    record.error_message = "Historical coverage unconfirmed"

    result = case.service._build_ingestion_result(record)

    assert result.status == ImportStatus.PARTIAL
    assert result.received_count == 0
    assert result.processed_count == 0
    assert result.last_committed_open_time is None

    assert result.error_message == "Historical coverage unconfirmed"


def test_build_ingestion_result_reconstructs_failed_import(
    persistence_case: SimpleNamespace,
) -> None:
    """Preserve failure counters without reporting committed writes."""

    case = persistence_case
    record = case.record

    record.status = "failed"
    record.received_count = 3
    record.invalid_count = 1
    record.error_message = "Normalization failed"

    result = case.service._build_ingestion_result(record)

    assert result.status == ImportStatus.FAILED
    assert result.received_count == 3
    assert result.invalid_count == 1
    assert result.processed_count == 0
    assert result.unprocessed_count == 2
    assert result.last_committed_open_time is None
    assert result.error_message == "Normalization failed"


@pytest.mark.parametrize(
    "status",
    ["pending", "running", "unknown"],
)
def test_build_ingestion_result_rejects_invalid_status(
    persistence_case: SimpleNamespace,
    status: str,
) -> None:
    """Reject records that do not represent a valid terminal result."""

    case = persistence_case
    case.record.status = status

    with pytest.raises(ValueError):
        case.service._build_ingestion_result(case.record)


@pytest.mark.parametrize(
    "invalid_field",
    [
        "received_count",
        "inserted_count",
        "invalid_count",
        "last_committed_open_time",
        "error_message",
    ],
)
def test_build_ingestion_result_rejects_inconsistent_metadata(
    persistence_case: SimpleNamespace,
    invalid_field: str,
) -> None:
    """Reject inconsistent terminal metadata during reconstruction."""

    case = persistence_case
    record = case.record

    # Establish an initially valid completed import.
    record.status = "completed"
    record.received_count = 3
    record.inserted_count = 3

    record.last_committed_open_time = case.candles[-1].open_time

    invalid_values = {
        "received_count": 2,
        "inserted_count": 2,
        "invalid_count": 1,
        "last_committed_open_time": None,
        "error_message": "Unexpected completion error",
    }

    # Introduce one inconsistent field per test case.
    setattr(
        record,
        invalid_field,
        invalid_values[invalid_field],
    )

    with pytest.raises(ValueError):
        case.service._build_ingestion_result(record)


def test_build_ingestion_result_has_no_external_side_effects(
    persistence_case: SimpleNamespace,
) -> None:
    """Reconstruct a result without database or provider operations."""

    case = persistence_case

    case.record.status = "failed"
    case.record.error_message = "Provider unavailable"

    case.service._build_ingestion_result(case.record)

    case.session_factory.assert_not_called()
    case.session_factory.begin.assert_not_called()

    case.provider.fetch_candles.assert_not_called()

    case.repository_constructor.assert_not_called()
    case.write_service_constructor.assert_not_called()


def test_ingest_rejects_unsupported_orchestrated_request() -> None:
    """Prevent orchestrated requests from bypassing ownership fencing."""

    from datetime import datetime, timezone

    from app.market_data.contracts import (
        MarketDataRequest,
        QuoteType,
        Timeframe,
    )

    # Create isolated dependencies to detect unintended side effects.
    session_factory = Mock()
    provider = Mock()

    service = MarketDataIngestionService(
        session_factory=session_factory,
        provider=provider,
    )

    # Create a valid standalone financial request.
    request = IngestionRequest(
        market_request=MarketDataRequest(
            instrument="XAU/USD",
            feed_code="default",
            timeframe=Timeframe.H1,
            quote_type=QuoteType.BID,
            start_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
            end_time=datetime(2026, 11, 17, tzinfo=timezone.utc),
        ),
    )

    # Convert it into an orchestrated request.
    orchestrated_request = replace(
        request,
        execution_context=IngestionExecutionContext(
            window_id=101,
            execution_token=uuid4(),
        ),
    )

    # Reject the unsupported mode before performing any work.
    with pytest.raises(
        MarketDataIngestionError,
        match="Historical orchestrated ingestion is not supported yet",
    ):
        service.ingest(orchestrated_request)

    # Verify that neither persistence nor retrieval was attempted.
    assert session_factory.mock_calls == []
    assert provider.mock_calls == []
