"""Unit tests for market-data query API schemas."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.market_data.contracts import Timeframe
from app.schemas.market_data_query import (
    CandlePageResponse,
    CandleQueryParams,
    CandleResponse,
    HistoricalDataMetadata,
    PaginationMetadata,
    SeriesMetadata,
)

UTC = timezone.utc


def utc_time(hour: int = 10) -> datetime:
    """Create a timezone-aware UTC timestamp for tests."""
    return datetime(2026, 11, 2, hour, tzinfo=UTC)


def valid_query(**overrides: object) -> dict[str, object]:
    """Build valid request parameters with optional overrides."""
    data: dict[str, object] = {
        "series_id": 1,
        "timeframe": "H1",
    }
    data.update(overrides)
    return data


def valid_candle(**overrides: object) -> dict[str, object]:
    """Build an example historical candle using exact Decimal values."""
    data: dict[str, object] = {
        "open_time": utc_time(),
        "open": Decimal("2730.10000000"),
        "high": Decimal("2734.20000000"),
        "low": Decimal("2728.50000000"),
        "close": Decimal("2732.70000000"),
        "volume": None,
        "is_complete": True,
        "revision_number": 1,
    }
    data.update(overrides)
    return data


def test_latest_query_uses_default_limit() -> None:
    """Latest queries require no historical boundaries."""
    query = CandleQueryParams(**valid_query())

    assert query.series_id == 1
    assert query.timeframe == Timeframe.H1
    assert query.limit == 200
    assert query.before is None
    assert query.start is None
    assert query.end is None


def test_older_query_accepts_exclusive_boundary() -> None:
    """Older-history queries accept one before boundary."""
    query = CandleQueryParams(**valid_query(before=utc_time()))

    assert query.before == utc_time()


def test_range_query_accepts_two_boundaries() -> None:
    """Range queries accept ordered UTC boundaries."""
    query = CandleQueryParams(
        **valid_query(
            start=utc_time(10),
            end=utc_time(12),
        )
    )

    assert query.start == utc_time(10)
    assert query.end == utc_time(12)


@pytest.mark.parametrize(
    "timeframe",
    ["M1", "M5", "M15", "H1", "H4", "D1"],
)
def test_supported_timeframes(timeframe: str) -> None:
    """Accept all six existing market-data timeframes."""
    query = CandleQueryParams(**valid_query(timeframe=timeframe))

    assert query.timeframe.value == timeframe


def test_rejects_unsupported_timeframe() -> None:
    """Reject timeframes outside the existing enum."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(timeframe="H2"))


@pytest.mark.parametrize("series_id", [0, -1])
def test_rejects_invalid_series_id(series_id: int) -> None:
    """A financial series identifier must be positive."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(series_id=series_id))


@pytest.mark.parametrize("limit", [0, -1, 5001])
def test_rejects_invalid_limit(limit: int) -> None:
    """Keep historical queries within the permitted limit."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(limit=limit))


def test_accepts_maximum_limit() -> None:
    """Accept the existing repository limit of 5000."""
    query = CandleQueryParams(**valid_query(limit=5000))

    assert query.limit == 5000


@pytest.mark.parametrize("field_name", ["before", "start", "end"])
def test_rejects_naive_timestamp(field_name: str) -> None:
    """Every supplied query timestamp must include timezone information."""
    values = valid_query()

    if field_name == "start":
        values.update(
            {
                "start": datetime(2026, 11, 2, 10),
                "end": utc_time(12),
            }
        )
    elif field_name == "end":
        values.update(
            {
                "start": utc_time(10),
                "end": datetime(2026, 11, 2, 12),
            }
        )
    else:
        values["before"] = datetime(2026, 11, 2, 10)

    with pytest.raises(ValidationError):
        CandleQueryParams(**values)


def test_normalizes_offset_timestamp_to_utc() -> None:
    """Normalize timezone-aware timestamps without changing the instant."""
    offset = timezone(timedelta(hours=8))
    local_time = datetime(2026, 11, 2, 18, tzinfo=offset)

    query = CandleQueryParams(**valid_query(before=local_time))

    assert query.before == utc_time(10)
    assert query.before.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "boundaries",
    [
        {"start": utc_time(10)},
        {"end": utc_time(12)},
    ],
)
def test_rejects_incomplete_range(
    boundaries: dict[str, datetime],
) -> None:
    """Reject requests with only one explicit range boundary."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(**boundaries))


def test_rejects_conflicting_query_modes() -> None:
    """Do not combine backward pagination and explicit ranges."""
    with pytest.raises(ValidationError):
        CandleQueryParams(
            **valid_query(
                before=utc_time(10),
                start=utc_time(9),
                end=utc_time(12),
            )
        )


@pytest.mark.parametrize(
    "start,end",
    [
        (utc_time(10), utc_time(10)),
        (utc_time(12), utc_time(10)),
    ],
)
def test_rejects_invalid_range_order(
    start: datetime,
    end: datetime,
) -> None:
    """Require a strictly increasing historical range."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(start=start, end=end))


def test_rejects_extra_query_fields() -> None:
    """Reject unknown parameters rather than silently accepting them."""
    with pytest.raises(ValidationError):
        CandleQueryParams(**valid_query(unexpected="value"))


def test_candle_preserves_decimal_strings() -> None:
    """Serialize exact OHLC values without converting to floats."""
    candle = CandleResponse(**valid_candle())
    payload = json.loads(candle.model_dump_json())

    assert payload["open"] == "2730.10000000"
    assert payload["high"] == "2734.20000000"
    assert payload["low"] == "2728.50000000"
    assert payload["close"] == "2732.70000000"

    # Internal financial values must remain Decimal.
    assert isinstance(candle.open, Decimal)


def test_missing_volume_remains_null() -> None:
    """Preserve unavailable volume as JSON null."""
    candle = CandleResponse(**valid_candle())
    payload = json.loads(candle.model_dump_json())

    assert candle.volume is None
    assert payload["volume"] is None


def test_available_volume_preserves_precision() -> None:
    """Serialize available volume without losing decimal places."""
    candle = CandleResponse(**valid_candle(volume=Decimal("125.25000000")))
    payload = json.loads(candle.model_dump_json())

    assert payload["volume"] == "125.25000000"


def test_rejects_invalid_candle_prices() -> None:
    """Reject impossible OHLC relationships at the response boundary."""
    with pytest.raises(ValidationError):
        CandleResponse(**valid_candle(high=Decimal("2720.00000000")))


def test_response_timestamp_uses_utc_z() -> None:
    """Use an unambiguous UTC opening timestamp in JSON."""
    offset = timezone(timedelta(hours=8))
    local_time = datetime(2026, 11, 2, 18, tzinfo=offset)

    candle = CandleResponse(**valid_candle(open_time=local_time))
    payload = json.loads(candle.model_dump_json())

    assert payload["open_time"] == "2026-11-02T10:00:00Z"


def test_pagination_requires_cursor_when_more_exists() -> None:
    """An available older page must have a usable boundary."""
    with pytest.raises(ValidationError):
        PaginationMetadata(has_more=True, next_before=None)


def test_pagination_rejects_cursor_when_exhausted() -> None:
    """Do not advertise a next cursor when no older page exists."""
    with pytest.raises(ValidationError):
        PaginationMetadata(
            has_more=False,
            next_before=utc_time(),
        )


def test_complete_candle_page_serialization() -> None:
    """Serialize the full response contract with source and quality data."""
    response = CandlePageResponse(
        series=SeriesMetadata(
            id=1,
            instrument="XAU/USD",
            source="dukascopy",
            feed="default",
            quote_type="bid",
            price_unit="USD",
        ),
        timeframe=Timeframe.H1,
        candles=[CandleResponse(**valid_candle())],
        pagination=PaginationMetadata(
            has_more=True,
            next_before=utc_time(),
        ),
        metadata=HistoricalDataMetadata(
            latest_available_open_time=utc_time(12),
        ),
    )

    payload = json.loads(response.model_dump_json())

    assert payload["series"]["instrument"] == "XAU/USD"
    assert payload["series"]["source"] == "dukascopy"
    assert payload["series"]["quote_type"] == "bid"
    assert payload["timeframe"] == "H1"
    assert len(payload["candles"]) == 1
    assert payload["pagination"]["has_more"] is True
    assert payload["pagination"]["next_before"] == "2026-11-02T10:00:00Z"
    assert payload["metadata"]["data_mode"] == "historical"
    assert payload["metadata"]["coverage_status"] == "unverified"
    assert payload["metadata"]["latest_available_open_time"] == "2026-11-02T12:00:00Z"


def test_empty_page_preserves_unavailable_metadata() -> None:
    """Represent missing historical data without inventing timestamps."""
    response = CandlePageResponse(
        series=SeriesMetadata(
            id=1,
            instrument="XAU/USD",
            source="dukascopy",
            feed="default",
            quote_type="bid",
            price_unit="USD",
        ),
        timeframe=Timeframe.M15,
        candles=[],
        pagination=PaginationMetadata(
            has_more=False,
            next_before=None,
        ),
        metadata=HistoricalDataMetadata(),
    )

    payload = json.loads(response.model_dump_json())

    assert payload["candles"] == []
    assert payload["pagination"]["next_before"] is None
    assert payload["metadata"]["latest_available_open_time"] is None


def test_candle_preserves_revision_number() -> None:
    """Tinitiyak na kasama ang actual revision number sa JSON response."""

    candle = CandleResponse(**valid_candle(revision_number=3))

    payload = json.loads(candle.model_dump_json())

    assert candle.revision_number == 3
    assert payload["revision_number"] == 3


@pytest.mark.parametrize(
    "revision_number",
    [0, -1, True, "1", 1.5, None],
)
def test_rejects_invalid_candle_revision_number(
    revision_number,
) -> None:
    """Tinitiyak na positive integer lamang ang valid revision number."""

    with pytest.raises(ValidationError):
        CandleResponse(**valid_candle(revision_number=revision_number))


def test_candle_requires_revision_number() -> None:
    """Tinitiyak na hindi nag-iimbento ang schema ng revision number."""

    data = valid_candle()

    data.pop("revision_number")

    with pytest.raises(ValidationError):
        CandleResponse(**data)
