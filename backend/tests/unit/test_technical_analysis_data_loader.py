from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, call

import pytest

from app.market_data.contracts import QuoteType, Timeframe
from app.models.market_candle import MarketCandle
from app.schemas.market_data_query import SeriesMetadata
from app.services import technical_analysis_service as service_module
from app.services.market_data_query_service import SeriesNotFoundError
from app.services.technical_analysis_service import (
    InvalidStoredMarketDataError,
    TechnicalAnalysisDataLoader,
)
from app.technical_analysis.contracts import (
    AnalysisSpec,
    EMAConfig,
    SMAConfig,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisSpecError,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


def make_candle(
    offset: int,
    *,
    series_id: int = 1,
    revision: int = 1,
) -> MarketCandle:
    """Gumagawa ng sample ORM candle para sa data loader tests."""

    return MarketCandle(
        series_id=series_id,
        timeframe=Timeframe.M1.value,
        open_time=BASE_TIME + timedelta(minutes=offset),
        open=Decimal("2000.00000001"),
        high=Decimal("2001.00000001"),
        low=Decimal("1999.00000001"),
        close=Decimal("2000.50000001"),
        is_complete=True,
        current_revision_number=revision,
    )


def make_spec(
    start: int = 10,
    end: int = 20,
    *,
    indicators: tuple = (SMAConfig(period=3),),
    market_structure: bool = False,
    as_of: datetime | None = None,
) -> AnalysisSpec:
    """Gumagawa ng valid analysis specification."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=start),
        end=BASE_TIME + timedelta(minutes=end),
        as_of=(as_of if as_of is not None else BASE_TIME + timedelta(minutes=end)),
        indicators=indicators,
        market_structure=market_structure,
    )


@pytest.fixture
def loader_dependencies(monkeypatch):
    """Gumagawa ng mocked snapshot at repositories para sa unit tests."""

    factory = MagicMock()

    session = MagicMock()

    snapshot = MagicMock()
    snapshot.return_value.__enter__.return_value = session

    query_service = MagicMock()

    query_service.get_series_metadata.return_value = SeriesMetadata(
        id=1,
        instrument="XAUUSD",
        source="dukascopy",
        feed="default",
        quote_type=QuoteType.BID,
        price_unit="USD",
    )

    repository = MagicMock()

    monkeypatch.setattr(
        service_module,
        "read_only_snapshot",
        snapshot,
    )

    monkeypatch.setattr(
        service_module,
        "MarketDataQueryService",
        MagicMock(return_value=query_service),
    )

    monkeypatch.setattr(
        service_module,
        "MarketCandleRepository",
        MagicMock(return_value=repository),
    )

    loader = TechnicalAnalysisDataLoader(factory)

    return loader, repository, query_service, snapshot


def test_retrieves_warmup_and_output_candles(loader_dependencies):
    """Sinisiguro na tama ang retrieval ng warm-up at output candles."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([make_candle(8), make_candle(9)], False),
        ([make_candle(10), make_candle(11)], False),
    ]

    spec = make_spec()

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=spec,
    )

    assert len(result.dataset.candles) == 4

    assert repository.list_complete_page.call_args_list == [
        call(
            series_id=1,
            timeframe=Timeframe.M1.value,
            limit=2,
            before=spec.start,
        ),
        call(
            series_id=1,
            timeframe=Timeframe.M1.value,
            limit=2000,
            start_time=spec.start,
            end_time=spec.end,
        ),
    ]


def test_preserves_chronological_order(loader_dependencies):
    """Sinisiguro na warm-up muna bago ang output candles."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([make_candle(8), make_candle(9)], False),
        ([make_candle(10), make_candle(11)], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(),
    )

    assert tuple(candle.open_time for candle in result.dataset.candles) == tuple(
        BASE_TIME + timedelta(minutes=index) for index in (8, 9, 10, 11)
    )


def test_preserves_decimal_prices_and_revision(loader_dependencies):
    """Sinisiguro na retained ang exact Decimal prices at revision."""

    loader, repository, _, _ = loader_dependencies

    candle = make_candle(10, revision=4)

    repository.list_complete_page.side_effect = [
        ([], False),
        ([candle], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(),
    )

    mapped = result.dataset.candles[0]

    assert mapped.open == Decimal("2000.00000001")
    assert mapped.close == Decimal("2000.50000001")

    assert isinstance(mapped.close, Decimal)

    assert mapped.revision_number == 4


def test_uses_shared_warmup_requirement(loader_dependencies):
    """Sinisiguro na maximum historical requirement ang nire-retrieve."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10)], False),
    ]

    spec = make_spec(
        indicators=(
            SMAConfig(period=20),
            EMAConfig(period=20),
        ),
        market_structure=True,
    )

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=spec,
    )

    warmup_query = repository.list_complete_page.call_args_list[0]

    assert warmup_query.kwargs["limit"] == 500

    assert result.warmup_plan.shared_warmup_candles == 500


def test_structure_only_request(loader_dependencies):
    """Sinisiguro na supported ang market structure-only retrieval."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10)], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(
            indicators=(),
            market_structure=True,
        ),
    )

    assert result.warmup_plan.requirements == ()
    assert result.warmup_plan.structure_context_candles == 500


def test_mid_candle_cutoff_excludes_unclosed_candle(
    loader_dependencies,
):
    """Sinisiguro na excluded ang candle na hindi pa complete sa cutoff."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10), make_candle(11)], False),
    ]

    spec = make_spec(
        as_of=BASE_TIME
        + timedelta(
            minutes=12,
            seconds=30,
        ),
    )

    loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=spec,
    )

    output_query = repository.list_complete_page.call_args_list[-1]

    assert output_query.kwargs["end_time"] == (BASE_TIME + timedelta(minutes=12))


@pytest.mark.parametrize(
    ("timeframe", "cutoff", "expected"),
    (
        (
            Timeframe.M1,
            datetime(2026, 12, 1, 10, 2, 30, tzinfo=UTC),
            datetime(2026, 12, 1, 10, 2, tzinfo=UTC),
        ),
        (
            Timeframe.M5,
            datetime(2026, 12, 1, 10, 7, tzinfo=UTC),
            datetime(2026, 12, 1, 10, 5, tzinfo=UTC),
        ),
        (
            Timeframe.M15,
            datetime(2026, 12, 1, 10, 20, tzinfo=UTC),
            datetime(2026, 12, 1, 10, 15, tzinfo=UTC),
        ),
        (
            Timeframe.H1,
            datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
            datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        ),
        (
            Timeframe.H4,
            datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
            datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
        ),
        (
            Timeframe.D1,
            datetime(2026, 12, 1, 15, 30, tzinfo=UTC),
            datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        ),
    ),
)
def test_cutoff_alignment(
    timeframe,
    cutoff,
    expected,
):
    """Sinusuri ang cutoff alignment sa lahat ng supported timeframes."""

    spec = AnalysisSpec(
        start=BASE_TIME,
        end=BASE_TIME + timedelta(days=1),
        as_of=cutoff,
        indicators=(SMAConfig(),),
    )

    assert (
        TechnicalAnalysisDataLoader._get_eligible_end(
            spec,
            timeframe,
        )
        == expected
    )


def test_no_eligible_output_candles(loader_dependencies):
    """Sinisiguro na walang candle query kapag walang eligible output."""

    loader, repository, query_service, _ = loader_dependencies

    spec = make_spec(
        as_of=BASE_TIME
        + timedelta(
            minutes=10,
            seconds=30,
        ),
    )

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=spec,
    )

    assert result.dataset.candles == ()

    repository.list_complete_page.assert_not_called()

    query_service.get_series_metadata.assert_called_once_with(
        series_id=1,
    )


def test_warmup_has_more_is_allowed(loader_dependencies):
    """Sinisiguro na hindi error kapag may mas lumang warm-up candles."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([make_candle(8), make_candle(9)], True),
        ([make_candle(10)], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(),
    )

    assert result.warmup_has_more is True


def test_output_has_more_is_rejected(loader_dependencies):
    """Sinisiguro na hindi silently truncated ang oversized output."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10)], True),
    ]

    with pytest.raises(AnalysisLimitExceededError):
        loader.load(
            series_id=1,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )


def test_empty_database_returns_empty_dataset(loader_dependencies):
    """Sinisiguro na valid ang empty historical dataset."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(),
    )

    assert result.dataset.candles == ()


def test_missing_series_is_not_silently_substituted(
    loader_dependencies,
):
    """Sinisiguro na hindi gumagamit ng ibang series kapag missing."""

    loader, repository, query_service, _ = loader_dependencies

    query_service.get_series_metadata.side_effect = SeriesNotFoundError(
        "Series not found"
    )

    with pytest.raises(SeriesNotFoundError):
        loader.load(
            series_id=1,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )

    repository.list_complete_page.assert_not_called()


@pytest.mark.parametrize(
    "series_id",
    (0, -1, True, "1", 9_223_372_036_854_775_808),
)
def test_invalid_series_id_rejected_before_database_access(
    loader_dependencies,
    series_id,
):
    """Sinisiguro na rejected ang invalid ID bago mag-query."""

    loader, _, _, snapshot = loader_dependencies

    with pytest.raises(InvalidAnalysisSpecError):
        loader.load(
            series_id=series_id,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )

    snapshot.assert_not_called()


def test_rejects_mixed_series_data(loader_dependencies):
    """Sinisiguro na hindi tinatanggap ang candles mula sa ibang series."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10, series_id=2)], False),
    ]

    with pytest.raises(InvalidStoredMarketDataError):
        loader.load(
            series_id=1,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )


def test_rejects_invalid_candle_revision(loader_dependencies):
    """Sinisiguro na rejected ang invalid stored candle revision."""

    loader, repository, _, _ = loader_dependencies

    repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10, revision=0)], False),
    ]

    with pytest.raises(InvalidStoredMarketDataError):
        loader.load(
            series_id=1,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )


def test_rejects_naive_stored_timestamp(loader_dependencies):
    """Sinisiguro na rejected ang timestamp na walang timezone."""

    loader, repository, _, _ = loader_dependencies

    candle = make_candle(10)

    candle.open_time = candle.open_time.replace(tzinfo=None)

    repository.list_complete_page.side_effect = [
        ([], False),
        ([candle], False),
    ]

    with pytest.raises(InvalidStoredMarketDataError):
        loader.load(
            series_id=1,
            timeframe=Timeframe.M1,
            spec=make_spec(),
        )


def test_normalizes_stored_timestamp_to_utc(loader_dependencies):
    """Sinisiguro na nako-convert sa UTC ang aware database timestamp."""

    loader, repository, _, _ = loader_dependencies

    candle = make_candle(10)

    candle.open_time = candle.open_time.astimezone(timezone(timedelta(hours=8)))

    repository.list_complete_page.side_effect = [
        ([], False),
        ([candle], False),
    ]

    result = loader.load(
        series_id=1,
        timeframe=Timeframe.M1,
        spec=make_spec(),
    )

    assert result.dataset.candles[0].open_time == (BASE_TIME + timedelta(minutes=10))

    assert result.dataset.candles[0].open_time.tzinfo is UTC
