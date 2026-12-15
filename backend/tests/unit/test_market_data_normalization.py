from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, Rounded, localcontext

import pytest

from app.market_data.contracts import ProviderCandle, Timeframe
from app.market_data.exceptions import (
    CandleNormalizationError,
    CandleNumericOverflowError,
    CandlePrecisionLossError,
    CandleTimestampAlignmentError,
    InvalidCandleValueError,
    MarketDataProviderError,
)
from app.market_data.normalization import (
    normalize_candle,
    normalize_price,
    normalize_timestamp,
    normalize_volume,
)
from app.services.market_candle_write_service import CandleInput


@pytest.fixture
def provider_candle() -> ProviderCandle:
    """Create a valid candle using our historical market data sample."""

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
# Normalization exception contracts
# ============================================================


@pytest.mark.parametrize(
    "exception_type",
    [
        InvalidCandleValueError,
        CandlePrecisionLossError,
        CandleNumericOverflowError,
        CandleTimestampAlignmentError,
    ],
)
def test_normalization_exception_hierarchy(
    exception_type: type[Exception],
) -> None:
    """Verify that normalization exceptions share a common base."""

    assert issubclass(
        exception_type,
        CandleNormalizationError,
    )


def test_normalization_errors_are_not_provider_errors() -> None:
    """Keep normalization failures separate from provider failures."""

    assert not issubclass(
        CandleNormalizationError,
        MarketDataProviderError,
    )


# ============================================================
# Financial price normalization
# ============================================================


@pytest.mark.parametrize(
    "original,expected",
    [
        ("3899.992", "3899.99200000"),
        ("3899.99212345", "3899.99212345"),
        ("3899.9920000000", "3899.99200000"),
        ("0.00000001", "0.00000001"),
        ("1E+3", "1000.00000000"),
        ("999999999999.99999999", "999999999999.99999999"),
    ],
)
def test_normalize_price_preserves_exact_value(
    original: str,
    expected: str,
) -> None:
    """Normalize valid prices without changing their numerical value."""

    value = Decimal(original)

    result = normalize_price(value)

    assert result == Decimal(expected)
    assert result == value
    assert result.as_tuple().exponent == -8


@pytest.mark.parametrize(
    "value",
    [
        "3899.992123456",
        "0.000000001",
        "1.000000001",
        "1E-100",
    ],
)
def test_normalize_price_rejects_precision_loss(
    value: str,
) -> None:
    """Reject prices requiring numerical rounding."""

    with pytest.raises(CandlePrecisionLossError):
        normalize_price(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [
        "1000000000000",
        "999999999999.999999991",
        "1E+100",
    ],
)
def test_normalize_price_rejects_overflow(
    value: str,
) -> None:
    """Reject prices exceeding NUMERIC(20, 8)."""

    with pytest.raises(CandleNumericOverflowError):
        normalize_price(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [
        "0",
        "-0",
        "-1",
        "-3899.992",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
    ],
)
def test_normalize_price_rejects_invalid_values(
    value: str,
) -> None:
    """Reject zero, negative and non-finite financial prices."""

    with pytest.raises(InvalidCandleValueError):
        normalize_price(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [3899, 3899.992, "3899.992", True, None],
)
def test_normalize_price_rejects_non_decimal_inputs(
    value: object,
) -> None:
    """Require Decimal at the financial normalization boundary."""

    with pytest.raises(InvalidCandleValueError):
        normalize_price(value)


def test_price_error_identifies_financial_field() -> None:
    """Include the affected field in normalization diagnostics."""

    with pytest.raises(
        CandlePrecisionLossError,
        match="close",
    ):
        normalize_price(
            Decimal("3899.992123456"),
            field_name="close",
        )


# ============================================================
# Optional volume normalization
# ============================================================


@pytest.mark.parametrize(
    "original,expected",
    [
        ("3.68862", "3.68862000"),
        ("0", "0.00000000"),
        ("-0", "0.00000000"),
        ("0.00000001", "0.00000001"),
        ("1.2500000000", "1.25000000"),
        ("9999999999999999.99999999", "9999999999999999.99999999"),
    ],
)
def test_normalize_volume_preserves_exact_value(
    original: str,
    expected: str,
) -> None:
    """Normalize valid volume without losing precision."""

    result = normalize_volume(Decimal(original))

    assert isinstance(result, Decimal)
    assert result == Decimal(expected)
    assert result == Decimal(original)
    assert result.as_tuple().exponent == -8

    # Require ordinary positive zero for zero-volume values.
    if result.is_zero():
        assert not result.is_signed()


def test_normalize_volume_preserves_missing_value() -> None:
    """Preserve missing volume rather than replacing it with zero."""

    assert normalize_volume(None) is None


@pytest.mark.parametrize(
    "value",
    [
        "0.000000001",
        "3.688621234",
        "1E-100",
    ],
)
def test_normalize_volume_rejects_precision_loss(
    value: str,
) -> None:
    """Reject volume requiring unsupported decimal precision."""

    with pytest.raises(CandlePrecisionLossError):
        normalize_volume(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [
        "10000000000000000",
        "9999999999999999.999999991",
        "1E+100",
    ],
)
def test_normalize_volume_rejects_overflow(
    value: str,
) -> None:
    """Reject values exceeding NUMERIC(24, 8)."""

    with pytest.raises(CandleNumericOverflowError):
        normalize_volume(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [
        "-1",
        "-0.00000001",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
    ],
)
def test_normalize_volume_rejects_invalid_values(
    value: str,
) -> None:
    """Reject negative and non-finite volume values."""

    with pytest.raises(InvalidCandleValueError):
        normalize_volume(Decimal(value))


@pytest.mark.parametrize(
    "value",
    [1, 1.25, "1.25", False],
)
def test_normalize_volume_rejects_non_decimal_inputs(
    value: object,
) -> None:
    """Reject unsupported volume input types."""

    with pytest.raises(InvalidCandleValueError):
        normalize_volume(value)


# ============================================================
# Decimal arithmetic context independence
# ============================================================


def test_normalization_ignores_ambient_precision() -> None:
    """Keep normalization independent of ambient Decimal precision."""

    with localcontext() as context:
        context.prec = 4

        result = normalize_price(Decimal("3899.992"))

        assert result == Decimal("3899.99200000")
        assert result.as_tuple().exponent == -8

        # Normalization must not modify the caller's context.
        assert context.prec == 4


def test_normalization_ignores_ambient_rounded_trap() -> None:
    """Allow harmless trailing-zero removal despite ambient traps."""

    with localcontext() as context:
        context.traps[Rounded] = True

        result = normalize_price(Decimal("3899.9920000000"))

        assert result == Decimal("3899.99200000")
        assert context.traps[Rounded] is True


def test_normalization_restores_context_after_failure() -> None:
    """Preserve the caller's context when normalization raises."""

    with localcontext() as context:
        context.prec = 6
        context.traps[Rounded] = True

        with pytest.raises(CandlePrecisionLossError):
            normalize_price(Decimal("3899.992123456"))

        assert context.prec == 6
        assert context.traps[Rounded] is True


# ============================================================
# UTC timestamp normalization and alignment
# ============================================================


@pytest.mark.parametrize(
    "timeframe,hour,minute",
    [
        (Timeframe.M1, 9, 17),
        (Timeframe.M5, 9, 5),
        (Timeframe.M15, 9, 15),
        (Timeframe.H1, 9, 0),
        (Timeframe.H4, 8, 0),
        (Timeframe.D1, 0, 0),
    ],
)
def test_accepts_aligned_timestamps(
    timeframe: Timeframe,
    hour: int,
    minute: int,
) -> None:
    """Accept valid UTC opening boundaries for every timeframe."""

    timestamp = datetime(
        2026,
        11,
        16,
        hour,
        minute,
        tzinfo=timezone.utc,
    )

    result = normalize_timestamp(
        timestamp,
        timeframe=timeframe,
    )

    assert result == timestamp
    assert result.tzinfo is timezone.utc


@pytest.mark.parametrize(
    "timeframe,hour,minute,second",
    [
        (Timeframe.M1, 9, 17, 1),
        (Timeframe.M5, 9, 7, 0),
        (Timeframe.M15, 9, 20, 0),
        (Timeframe.H1, 9, 17, 0),
        (Timeframe.H4, 9, 0, 0),
        (Timeframe.D1, 8, 0, 0),
    ],
)
def test_rejects_misaligned_timestamps(
    timeframe: Timeframe,
    hour: int,
    minute: int,
    second: int,
) -> None:
    """Reject invalid opening boundaries for every timeframe."""

    timestamp = datetime(
        2026,
        11,
        16,
        hour,
        minute,
        second,
        tzinfo=timezone.utc,
    )

    with pytest.raises(CandleTimestampAlignmentError):
        normalize_timestamp(
            timestamp,
            timeframe=timeframe,
        )


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_rejects_nonzero_microseconds(
    timeframe: Timeframe,
) -> None:
    """Reject fractional timestamps for all supported timeframes."""

    timestamp = datetime(
        2026,
        11,
        16,
        microsecond=1,
        tzinfo=timezone.utc,
    )

    with pytest.raises(CandleTimestampAlignmentError):
        normalize_timestamp(
            timestamp,
            timeframe=timeframe,
        )


def test_normalizes_timezone_before_alignment() -> None:
    """Check timeframe alignment after conversion to UTC."""

    timestamp = datetime(
        2026,
        11,
        16,
        8,
        tzinfo=timezone(timedelta(hours=8)),
    )

    result = normalize_timestamp(
        timestamp,
        timeframe=Timeframe.D1,
    )

    assert result == datetime(2026, 11, 16, tzinfo=timezone.utc)

    assert result.tzinfo is timezone.utc


def test_normalizes_timestamp_across_date_boundary() -> None:
    """Preserve the absolute instant when UTC conversion changes the date."""

    timestamp = datetime(
        2026,
        11,
        16,
        4,
        tzinfo=timezone(timedelta(hours=8)),
    )

    result = normalize_timestamp(
        timestamp,
        timeframe=Timeframe.H4,
    )

    assert result == datetime(
        2026,
        11,
        15,
        20,
        tzinfo=timezone.utc,
    )


def test_rejects_naive_timestamp() -> None:
    """Reject timestamps without timezone information."""

    with pytest.raises(InvalidCandleValueError):
        normalize_timestamp(
            datetime(2026, 11, 16),
            timeframe=Timeframe.H1,
        )


@pytest.mark.parametrize(
    "value",
    ["2026-11-16", 123456789, None, True],
)
def test_rejects_invalid_timestamp_types(
    value: object,
) -> None:
    """Require an actual datetime object."""

    with pytest.raises(InvalidCandleValueError):
        normalize_timestamp(
            value,
            timeframe=Timeframe.H1,
        )


@pytest.mark.parametrize(
    "timeframe",
    ["H2", "unknown", "", None],
)
def test_rejects_unsupported_timeframes(
    timeframe: object,
) -> None:
    """Reject unsupported timeframe identifiers."""

    timestamp = datetime(2026, 11, 16, tzinfo=timezone.utc)

    with pytest.raises(InvalidCandleValueError):
        normalize_timestamp(
            timestamp,
            timeframe=timeframe,
        )


def test_timestamp_accepts_supported_string_timeframe() -> None:
    """Preserve supported string-to-enum conversion behavior."""

    timestamp = datetime(2026, 11, 16, tzinfo=timezone.utc)

    result = normalize_timestamp(
        timestamp,
        timeframe="H1",
    )

    assert result == timestamp


# ============================================================
# Canonical candle normalization
# ============================================================


def test_normalize_candle_constructs_persistence_input(
    provider_candle: ProviderCandle,
) -> None:
    """Convert a ProviderCandle into the existing CandleInput contract."""

    result = normalize_candle(
        provider_candle,
        series_id=1,
        timeframe=Timeframe.H1,
    )

    assert isinstance(result, CandleInput)

    assert result.series_id == 1
    assert result.timeframe == "H1"
    assert result.open_time == provider_candle.open_time
    assert result.open_time.tzinfo is timezone.utc

    # Verify numerical equality and exact storage scale.
    for field_name in ("open", "high", "low", "close", "volume"):
        actual = getattr(result, field_name)
        original = getattr(provider_candle, field_name)

        assert actual == original
        assert isinstance(actual, Decimal)
        assert actual.as_tuple().exponent == -8

    assert result.is_complete is True


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_normalize_candle_supports_all_timeframes(
    provider_candle: ProviderCandle,
    timeframe: Timeframe,
) -> None:
    """Transform a midnight candle under each supported timeframe."""

    result = normalize_candle(
        provider_candle,
        series_id=1,
        timeframe=timeframe,
    )

    assert result.timeframe == timeframe.value


@pytest.mark.parametrize(
    "series_id",
    [1, 100, 9_223_372_036_854_775_807],
)
def test_normalize_candle_accepts_valid_series_ids(
    provider_candle: ProviderCandle,
    series_id: int,
) -> None:
    """Accept valid positive BIGINT identifiers."""

    result = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    assert result.series_id == series_id


@pytest.mark.parametrize(
    "series_id",
    [0, -1, True, False, "1", 1.5, None],
)
def test_normalize_candle_rejects_invalid_series_ids(
    provider_candle: ProviderCandle,
    series_id: object,
) -> None:
    """Reject invalid database series identifiers."""

    with pytest.raises(InvalidCandleValueError):
        normalize_candle(
            provider_candle,
            series_id=series_id,
            timeframe=Timeframe.H1,
        )


def test_normalize_candle_rejects_series_id_overflow(
    provider_candle: ProviderCandle,
) -> None:
    """Reject series identifiers exceeding PostgreSQL BIGINT."""

    with pytest.raises(CandleNumericOverflowError):
        normalize_candle(
            provider_candle,
            series_id=9_223_372_036_854_775_808,
            timeframe=Timeframe.H1,
        )


@pytest.mark.parametrize(
    "candle",
    [None, {}, "invalid candle"],
)
def test_normalize_candle_rejects_invalid_object(
    candle: object,
) -> None:
    """Require the existing ProviderCandle contract."""

    with pytest.raises(InvalidCandleValueError):
        normalize_candle(
            candle,
            series_id=1,
            timeframe=Timeframe.H1,
        )


def test_normalize_candle_rejects_unsupported_timeframe(
    provider_candle: ProviderCandle,
) -> None:
    """Reject unsupported persistence timeframe identifiers."""

    with pytest.raises(InvalidCandleValueError):
        normalize_candle(
            provider_candle,
            series_id=1,
            timeframe="H2",
        )


def test_normalize_candle_preserves_missing_volume(
    provider_candle: ProviderCandle,
) -> None:
    """Preserve unavailable volume in the persistence input."""

    candle = replace(
        provider_candle,
        volume=None,
    )

    result = normalize_candle(
        candle,
        series_id=1,
        timeframe=Timeframe.H1,
    )

    assert result.volume is None


@pytest.mark.parametrize("is_complete", [True, False])
def test_normalize_candle_preserves_completeness(
    provider_candle: ProviderCandle,
    is_complete: bool,
) -> None:
    """Preserve the provider's original completeness flag."""

    candle = replace(
        provider_candle,
        is_complete=is_complete,
    )

    result = normalize_candle(
        candle,
        series_id=1,
        timeframe=Timeframe.H1,
    )

    assert result.is_complete is is_complete


@pytest.mark.parametrize(
    "field_name,value",
    [
        ("open", "3899.992123456"),
        ("high", "3900.252123456"),
        ("low", "3882.325123456"),
        ("close", "3888.943123456"),
        ("volume", "3.688621234"),
    ],
)
def test_normalize_candle_rejects_precision_loss(
    provider_candle: ProviderCandle,
    field_name: str,
    value: str,
) -> None:
    """Reject the complete transformation if any field loses precision."""

    candle = replace(
        provider_candle,
        **{field_name: Decimal(value)},
    )

    with pytest.raises(
        CandlePrecisionLossError,
        match=field_name,
    ):
        normalize_candle(
            candle,
            series_id=1,
            timeframe=Timeframe.H1,
        )


def test_normalize_candle_rejects_numeric_overflow(
    provider_candle: ProviderCandle,
) -> None:
    """Reject a candle containing an unrepresentable price."""

    candle = replace(
        provider_candle,
        high=Decimal("1000000000000"),
    )

    with pytest.raises(
        CandleNumericOverflowError,
        match="high",
    ):
        normalize_candle(
            candle,
            series_id=1,
            timeframe=Timeframe.H1,
        )


def test_normalize_candle_rejects_misaligned_timestamp(
    provider_candle: ProviderCandle,
) -> None:
    """Reject the complete candle when timestamp alignment fails."""

    candle = replace(
        provider_candle,
        open_time=datetime(
            2026,
            11,
            16,
            9,
            17,
            tzinfo=timezone.utc,
        ),
    )

    with pytest.raises(CandleTimestampAlignmentError):
        normalize_candle(
            candle,
            series_id=1,
            timeframe=Timeframe.H1,
        )


def test_normalization_does_not_modify_original_candle(
    provider_candle: ProviderCandle,
) -> None:
    """Ensure that normalization creates a separate immutable input."""

    original = replace(provider_candle)

    result = normalize_candle(
        provider_candle,
        series_id=1,
        timeframe=Timeframe.H1,
    )

    assert provider_candle == original

    assert provider_candle.open.as_tuple().exponent == -3
    assert result.open.as_tuple().exponent == -8
