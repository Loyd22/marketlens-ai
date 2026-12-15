from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)


@pytest.fixture
def valid_request() -> MarketDataRequest:
    """Create a reusable valid historical market data request."""

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 17, tzinfo=timezone.utc),
    )


@pytest.fixture
def valid_candle() -> ProviderCandle:
    """Create a reusable valid historical candle."""

    return ProviderCandle(
        open_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
        open=Decimal("3899.992"),
        high=Decimal("3900.252"),
        low=Decimal("3882.325"),
        close=Decimal("3888.943"),
        volume=Decimal("3.68862"),
        is_complete=True,
    )


# ============================================================
# Timeframe and quote type tests
# ============================================================


def test_supported_timeframes() -> None:
    """Verify that supported timeframes match the application contract."""

    assert {item.value for item in Timeframe} == {
        "M1",
        "M5",
        "M15",
        "H1",
        "H4",
        "D1",
    }


def test_supported_quote_types() -> None:
    """Verify that all supported quote types are available."""

    assert {item.value for item in QuoteType} == {
        "bid",
        "ask",
        "mid",
    }


# ============================================================
# MarketDataRequest tests
# ============================================================


def test_valid_market_data_request(
    valid_request: MarketDataRequest,
) -> None:
    """Verify that a valid request preserves its expected values."""

    assert valid_request.instrument == "XAU/USD"
    assert valid_request.feed_code == "default"
    assert valid_request.timeframe is Timeframe.H1
    assert valid_request.quote_type is QuoteType.BID
    assert valid_request.start_time.tzinfo is timezone.utc
    assert valid_request.end_time.tzinfo is timezone.utc


def test_request_normalizes_string_values(
    valid_request: MarketDataRequest,
) -> None:
    """Verify that identifiers and supported enum strings are normalized."""

    request = replace(
        valid_request,
        instrument=" XAU/USD ",
        feed_code=" default ",
        timeframe="H1",
        quote_type="bid",
    )

    assert request.instrument == "XAU/USD"
    assert request.feed_code == "default"
    assert request.timeframe is Timeframe.H1
    assert request.quote_type is QuoteType.BID


@pytest.mark.parametrize(
    "field_name,value",
    [
        ("instrument", ""),
        ("instrument", "   "),
        ("instrument", None),
        ("feed_code", ""),
        ("feed_code", "   "),
        ("feed_code", None),
        ("timeframe", "H2"),
        ("quote_type", "unknown"),
    ],
)
def test_request_rejects_invalid_fields(
    valid_request: MarketDataRequest,
    field_name: str,
    value: object,
) -> None:
    """Reject invalid request identifiers, timeframes and quote types."""

    with pytest.raises(ValueError):
        replace(valid_request, **{field_name: value})


@pytest.mark.parametrize("field_name", ["start_time", "end_time"])
def test_request_rejects_naive_timestamps(
    valid_request: MarketDataRequest,
    field_name: str,
) -> None:
    """Reject timestamps without timezone information."""

    with pytest.raises(ValueError, match="timezone-aware"):
        replace(
            valid_request,
            **{field_name: datetime(2026, 11, 16)},
        )


@pytest.mark.parametrize("field_name", ["start_time", "end_time"])
def test_request_rejects_invalid_timestamp_type(
    valid_request: MarketDataRequest,
    field_name: str,
) -> None:
    """Reject timestamp values that are not datetime objects."""

    with pytest.raises(TypeError, match="datetime"):
        replace(
            valid_request,
            **{field_name: "2026-11-16"},
        )


def test_request_normalizes_timestamps_to_utc(
    valid_request: MarketDataRequest,
) -> None:
    """Convert timezone-aware request timestamps to UTC."""

    philippine_timezone = timezone(timedelta(hours=8))

    request = replace(
        valid_request,
        start_time=datetime(2026, 11, 16, 8, tzinfo=philippine_timezone),
        end_time=datetime(2026, 11, 17, 8, tzinfo=philippine_timezone),
    )

    assert request.start_time == valid_request.start_time
    assert request.end_time == valid_request.end_time
    assert request.start_time.tzinfo is timezone.utc
    assert request.end_time.tzinfo is timezone.utc


@pytest.mark.parametrize("offset_hours", [0, -1])
def test_request_rejects_invalid_date_range(
    valid_request: MarketDataRequest,
    offset_hours: int,
) -> None:
    """Reject equal or reversed historical date ranges."""

    with pytest.raises(ValueError, match="Start time"):
        replace(
            valid_request,
            end_time=valid_request.start_time + timedelta(hours=offset_hours),
        )


def test_request_is_immutable(
    valid_request: MarketDataRequest,
) -> None:
    """Prevent request attributes from being reassigned."""

    with pytest.raises(FrozenInstanceError):
        valid_request.timeframe = Timeframe.M5


# ============================================================
# ProviderCandle tests
# ============================================================


def test_valid_provider_candle(
    valid_candle: ProviderCandle,
) -> None:
    """Verify that valid candle values are preserved."""

    assert valid_candle.open == Decimal("3899.992")
    assert valid_candle.high == Decimal("3900.252")
    assert valid_candle.low == Decimal("3882.325")
    assert valid_candle.close == Decimal("3888.943")
    assert valid_candle.volume == Decimal("3.68862")
    assert valid_candle.open_time.tzinfo is timezone.utc
    assert valid_candle.is_complete is True


@pytest.mark.parametrize("volume", [None, Decimal("0")])
def test_candle_accepts_optional_volume(
    valid_candle: ProviderCandle,
    volume: Decimal | None,
) -> None:
    """Allow missing volume and valid zero volume."""

    candle = replace(valid_candle, volume=volume)

    assert candle.volume == volume


@pytest.mark.parametrize(
    "field_name",
    ["open", "high", "low", "close"],
)
@pytest.mark.parametrize(
    "value",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_candle_rejects_invalid_prices(
    valid_candle: ProviderCandle,
    field_name: str,
    value: Decimal,
) -> None:
    """Reject nonpositive and non-finite financial prices."""

    with pytest.raises(ValueError):
        replace(valid_candle, **{field_name: value})


@pytest.mark.parametrize(
    "field_name",
    ["open", "high", "low", "close"],
)
def test_candle_rejects_float_prices(
    valid_candle: ProviderCandle,
    field_name: str,
) -> None:
    """Require Decimal rather than float for financial prices."""

    with pytest.raises(TypeError, match="Decimal"):
        replace(valid_candle, **{field_name: 3900.0})


@pytest.mark.parametrize(
    "field_name,value",
    [
        ("high", Decimal("3800")),
        ("high", Decimal("3890")),
        ("low", Decimal("3895")),
        ("open", Decimal("4000")),
        ("close", Decimal("3800")),
    ],
)
def test_candle_rejects_invalid_ohlc(
    valid_candle: ProviderCandle,
    field_name: str,
    value: Decimal,
) -> None:
    """Reject inconsistent relationships between OHLC prices."""

    with pytest.raises(ValueError):
        replace(valid_candle, **{field_name: value})


@pytest.mark.parametrize(
    "volume",
    [
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_candle_rejects_invalid_volume(
    valid_candle: ProviderCandle,
    volume: Decimal,
) -> None:
    """Reject negative and non-finite volume values."""

    with pytest.raises(ValueError):
        replace(valid_candle, volume=volume)


def test_candle_rejects_float_volume(
    valid_candle: ProviderCandle,
) -> None:
    """Require Decimal or None for provider volume."""

    with pytest.raises(TypeError, match="Decimal"):
        replace(valid_candle, volume=1.5)


def test_candle_rejects_naive_timestamp(
    valid_candle: ProviderCandle,
) -> None:
    """Reject candle timestamps without timezone information."""

    with pytest.raises(ValueError, match="timezone-aware"):
        replace(
            valid_candle,
            open_time=datetime(2026, 11, 16),
        )


def test_candle_rejects_invalid_timestamp_type(
    valid_candle: ProviderCandle,
) -> None:
    """Reject candle timestamps that are not datetime objects."""

    with pytest.raises(TypeError, match="datetime"):
        replace(valid_candle, open_time="2026-11-16")


def test_candle_normalizes_timestamp_to_utc(
    valid_candle: ProviderCandle,
) -> None:
    """Normalize a timezone-aware candle timestamp to UTC."""

    philippine_timezone = timezone(timedelta(hours=8))

    candle = replace(
        valid_candle,
        open_time=datetime(2026, 11, 16, 8, tzinfo=philippine_timezone),
    )

    assert candle.open_time == valid_candle.open_time
    assert candle.open_time.tzinfo is timezone.utc


def test_candle_accepts_incomplete_period(
    valid_candle: ProviderCandle,
) -> None:
    """Allow a candle whose period has not finished."""

    candle = replace(valid_candle, is_complete=False)

    assert candle.is_complete is False


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_candle_rejects_non_boolean_completeness(
    valid_candle: ProviderCandle,
    value: object,
) -> None:
    """Require an actual boolean completeness flag."""

    with pytest.raises(TypeError, match="boolean"):
        replace(valid_candle, is_complete=value)


def test_candle_is_immutable(
    valid_candle: ProviderCandle,
) -> None:
    """Prevent validated candle attributes from being reassigned."""

    with pytest.raises(FrozenInstanceError):
        valid_candle.close = Decimal("3890")
