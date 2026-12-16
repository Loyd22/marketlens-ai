"""PostgreSQL integration tests for complete-candle chart pagination."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.instrument import Instrument
from app.models.market_candle import MarketCandle
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)

BASE_TIME = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture
def chart_case(
    db_session: Session,
) -> tuple[MarketCandleRepository, int, int]:
    """Create two isolated financial series for chart query tests."""
    suffix = uuid4().hex[:10]

    instrument = Instrument(
        symbol=f"C/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Chart Test Gold",
    )
    source = MarketDataSource(
        code=f"chart_{suffix}",
        name="Chart Test Provider",
    )
    db_session.add_all([instrument, source])
    db_session.flush()

    first = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )
    second = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="ask",
        price_unit="USD",
    )
    db_session.add_all([first, second])
    db_session.flush()

    return MarketCandleRepository(db_session), first.id, second.id


def add_candle(
    db_session: Session,
    *,
    series_id: int,
    hour: int,
    timeframe: str = "H1",
    is_complete: bool = True,
) -> MarketCandle:
    """Insert one deterministic synthetic candle for SQL verification."""
    price = Decimal("2700.00000000") + Decimal(hour)

    candle = MarketCandle(
        series_id=series_id,
        timeframe=timeframe,
        open_time=BASE_TIME + timedelta(hours=hour),
        open=price,
        high=price + Decimal("2.00000000"),
        low=price - Decimal("2.00000000"),
        close=price + Decimal("1.00000000"),
        volume=None,
        is_complete=is_complete,
        current_revision_number=1,
    )
    db_session.add(candle)
    db_session.flush()

    return candle


def hours(candles: list[MarketCandle]) -> list[int]:
    """Extract hour offsets from returned candle opening timestamps."""
    return [
        int((candle.open_time - BASE_TIME).total_seconds() // 3600)
        for candle in candles
    ]


def test_latest_returns_newest_candles_ascending(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Return the newest records in chronological order."""
    repository, series_id, _ = chart_case

    for hour in range(6):
        add_candle(db_session, series_id=series_id, hour=hour)

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        limit=3,
    )

    assert hours(page) == [3, 4, 5]
    assert has_more is True


def test_backward_pagination_is_exclusive(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Retrieve adjacent historical pages without duplicate candles."""
    repository, series_id, _ = chart_case

    for hour in range(6):
        add_candle(db_session, series_id=series_id, hour=hour)

    newest, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        limit=3,
    )

    assert has_more is True

    older, older_has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        limit=3,
        before=newest[0].open_time,
    )

    assert hours(newest) == [3, 4, 5]
    assert hours(older) == [0, 1, 2]
    assert older_has_more is False

    assert set(hours(newest)).isdisjoint(hours(older))


def test_incomplete_candles_do_not_consume_limit(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Exclude incomplete records in SQL before applying LIMIT."""
    repository, series_id, _ = chart_case

    for hour in range(5):
        add_candle(
            db_session,
            series_id=series_id,
            hour=hour,
            is_complete=(hour != 4),
        )

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        limit=3,
    )

    assert hours(page) == [1, 2, 3]
    assert all(candle.is_complete for candle in page)
    assert has_more is True


def test_range_uses_half_open_boundaries(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Include the start and exclude the end of a time range."""
    repository, series_id, _ = chart_case

    for hour in range(6):
        add_candle(db_session, series_id=series_id, hour=hour)

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        start_time=BASE_TIME + timedelta(hours=1),
        end_time=BASE_TIME + timedelta(hours=4),
        limit=10,
    )

    assert hours(page) == [1, 2, 3]
    assert has_more is False


def test_range_limit_selects_newest_matching_records(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Keep the newest bounded candles inside a requested range."""
    repository, series_id, _ = chart_case

    for hour in range(6):
        add_candle(db_session, series_id=series_id, hour=hour)

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        start_time=BASE_TIME + timedelta(hours=1),
        end_time=BASE_TIME + timedelta(hours=5),
        limit=2,
    )

    assert hours(page) == [3, 4]
    assert has_more is True


def test_no_extra_record_means_no_more_pages(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Return false when the matching count equals the requested limit."""
    repository, series_id, _ = chart_case

    for hour in range(3):
        add_candle(db_session, series_id=series_id, hour=hour)

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
        limit=3,
    )

    assert hours(page) == [0, 1, 2]
    assert has_more is False


def test_empty_series_returns_empty_page(
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Represent no candles without constructing synthetic records."""
    repository, series_id, _ = chart_case

    page, has_more = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
    )

    assert page == []
    assert has_more is False


def test_series_identity_isolation(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Prevent BID and ASK series from being mixed in one page."""
    repository, bid_id, ask_id = chart_case

    add_candle(db_session, series_id=bid_id, hour=0)
    add_candle(db_session, series_id=bid_id, hour=1)
    add_candle(db_session, series_id=ask_id, hour=2)

    page, _ = repository.list_complete_page(
        series_id=bid_id,
        timeframe="H1",
    )

    assert hours(page) == [0, 1]
    assert all(candle.series_id == bid_id for candle in page)


def test_timeframe_isolation(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Avoid mixing different timeframes within the same series."""
    repository, series_id, _ = chart_case

    add_candle(db_session, series_id=series_id, hour=0, timeframe="H1")
    add_candle(db_session, series_id=series_id, hour=1, timeframe="M15")

    page, _ = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
    )

    assert hours(page) == [0]


@pytest.mark.parametrize("limit", [0, -1, 5001])
def test_invalid_limits_are_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
    limit: int,
) -> None:
    """Reject page sizes outside the existing repository limit."""
    repository, series_id, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
            limit=limit,
        )


@pytest.mark.parametrize("series_id", [0, -1])
def test_invalid_series_ids_are_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
    series_id: int,
) -> None:
    """Reject nonpositive financial identity keys."""
    repository, _, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
        )


def test_naive_cursor_is_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Reject timestamps without timezone information."""
    repository, series_id, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
            before=datetime(2026, 11, 1),
        )


def test_conflicting_query_modes_are_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Prevent backward cursors from mixing with explicit ranges."""
    repository, series_id, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
            before=BASE_TIME,
            start_time=BASE_TIME,
            end_time=BASE_TIME + timedelta(hours=1),
        )


def test_incomplete_range_is_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Require both boundaries of an explicit historical range."""
    repository, series_id, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
            start_time=BASE_TIME,
        )


def test_reversed_range_is_rejected(
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Reject a range whose start does not precede its end."""
    repository, series_id, _ = chart_case

    with pytest.raises(ValueError):
        repository.list_complete_page(
            series_id=series_id,
            timeframe="H1",
            start_time=BASE_TIME + timedelta(hours=2),
            end_time=BASE_TIME,
        )


def test_exact_decimal_prices_and_null_volume_survive_query(
    db_session: Session,
    chart_case: tuple[MarketCandleRepository, int, int],
) -> None:
    """Preserve SQL NUMERIC precision and unavailable volume."""
    repository, series_id, _ = chart_case

    add_candle(db_session, series_id=series_id, hour=0)

    page, _ = repository.list_complete_page(
        series_id=series_id,
        timeframe="H1",
    )

    assert page[0].open == Decimal("2700.00000000")
    assert page[0].volume is None
    assert isinstance(page[0].open, Decimal)
