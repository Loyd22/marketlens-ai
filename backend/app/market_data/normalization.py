from datetime import datetime, timezone
from decimal import (
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    localcontext,
)
from typing import Final

from app.market_data.contracts import ProviderCandle, Timeframe
from app.market_data.exceptions import (
    CandleNumericOverflowError,
    CandlePrecisionLossError,
    CandleTimestampAlignmentError,
    InvalidCandleValueError,
)
from app.services.market_candle_write_service import CandleInput

# Define the exact decimal scale used by candle storage.
_STORAGE_QUANTUM: Final[Decimal] = Decimal("0.00000001")

# Define the maximum price supported by NUMERIC(20, 8).
_MAX_PRICE: Final[Decimal] = Decimal("999999999999.99999999")

# Define the maximum volume supported by NUMERIC(24, 8).
_MAX_VOLUME: Final[Decimal] = Decimal("9999999999999999.99999999")

# Define the maximum signed PostgreSQL BIGINT identifier.
_MAX_SERIES_ID: Final[int] = 9_223_372_036_854_775_807

# Provide sufficient precision for all supported storage values.
_NORMALIZATION_PRECISION: Final[int] = 32

# Define fixed UTC candle durations for the supported feed policy.
_UTC_TIMEFRAME_SECONDS: Final[dict[Timeframe, int]] = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
}


def _normalize_decimal(
    value: Decimal,
    *,
    field_name: str,
    maximum: Decimal,
    allow_zero: bool,
) -> Decimal:
    """Normalize a financial value without losing numerical precision."""

    # Require Decimal values at the normalization boundary.
    if not isinstance(value, Decimal):
        raise InvalidCandleValueError(f"{field_name} must be a Decimal")

    # Reject NaN, signaling NaN and infinite values.
    if not value.is_finite():
        raise InvalidCandleValueError(f"{field_name} must be finite")

    # Reject negative values.
    if value < 0:
        raise InvalidCandleValueError(f"{field_name} must not be negative")

    # Prices must be strictly positive.
    if not allow_zero and value.is_zero():
        raise InvalidCandleValueError(f"{field_name} must be positive")

    # Reject values exceeding the database storage capacity.
    if value > maximum:
        raise CandleNumericOverflowError(
            f"{field_name} exceeds the supported storage capacity"
        )

    # Use an independent Decimal context for deterministic behavior.
    context = Context(
        prec=_NORMALIZATION_PRECISION,
        traps=[Inexact, InvalidOperation],
    )

    try:
        with localcontext(context):
            # Normalize signed zero to ordinary positive zero.
            if value.is_zero():
                value = Decimal("0")

            # Reject any operation that changes the numerical value.
            normalized = value.quantize(_STORAGE_QUANTUM)

    except Inexact as exc:
        # Reject meaningful digits beyond the supported decimal scale.
        raise CandlePrecisionLossError(
            f"{field_name} cannot be represented exactly at eight decimal places"
        ) from exc

    except InvalidOperation as exc:
        # Reject unexpected Decimal representation failures.
        raise InvalidCandleValueError(f"{field_name} could not be normalized") from exc

    return normalized


def normalize_price(
    value: Decimal,
    *,
    field_name: str = "price",
) -> Decimal:
    """Normalize a strictly positive price for NUMERIC(20, 8)."""

    return _normalize_decimal(
        value,
        field_name=field_name,
        maximum=_MAX_PRICE,
        allow_zero=False,
    )


def normalize_volume(
    value: Decimal | None,
) -> Decimal | None:
    """Normalize optional volume for NUMERIC(24, 8)."""

    # Preserve missing volume rather than replacing it with zero.
    if value is None:
        return None

    return _normalize_decimal(
        value,
        field_name="volume",
        maximum=_MAX_VOLUME,
        allow_zero=True,
    )


def normalize_timestamp(
    value: datetime,
    *,
    timeframe: Timeframe,
) -> datetime:
    """Normalize and validate a candle's fixed UTC opening boundary."""

    # Require a valid datetime input.
    if not isinstance(value, datetime):
        raise InvalidCandleValueError("Candle opening time must be a datetime")

    # Reject timestamps that do not identify an absolute instant.
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidCandleValueError("Candle opening time must be timezone-aware")

    # Resolve the supported timeframe without accepting unknown values.
    try:
        timeframe = Timeframe(timeframe)

    except (TypeError, ValueError) as exc:
        raise InvalidCandleValueError(
            f"Unsupported candle timeframe: {timeframe}"
        ) from exc

    # Normalize the timestamp to UTC before checking alignment.
    try:
        open_time = value.astimezone(timezone.utc)

    except (OverflowError, ValueError) as exc:
        raise InvalidCandleValueError(
            "Candle opening time could not be normalized to UTC"
        ) from exc

    # Resolve the expected candle duration.
    duration_seconds = _UTC_TIMEFRAME_SECONDS[timeframe]

    # Calculate elapsed whole seconds since UTC midnight.
    seconds_since_midnight = (
        open_time.hour * 3600 + open_time.minute * 60 + open_time.second
    )

    # Reject timestamps that are not exact timeframe boundaries.
    if open_time.microsecond != 0 or seconds_since_midnight % duration_seconds != 0:
        raise CandleTimestampAlignmentError(
            f"Candle opening time {open_time.isoformat()} "
            f"is not aligned with timeframe {timeframe.value}"
        )

    return open_time


def _validate_series_id(series_id: int) -> None:
    """Validate a market data series identifier for database storage."""

    # Reject boolean values and non-integer identifiers.
    if isinstance(series_id, bool) or not isinstance(series_id, int):
        raise InvalidCandleValueError("Series ID must be an integer")

    # Require a strictly positive database identifier.
    if series_id <= 0:
        raise InvalidCandleValueError("Series ID must be positive")

    # Protect against PostgreSQL BIGINT overflow.
    if series_id > _MAX_SERIES_ID:
        raise CandleNumericOverflowError(
            "Series ID exceeds the supported BIGINT capacity"
        )


def normalize_candle(
    candle: ProviderCandle,
    *,
    series_id: int,
    timeframe: Timeframe,
) -> CandleInput:
    """Convert a provider candle into a validated persistence input."""

    # Require the existing canonical provider contract.
    if not isinstance(candle, ProviderCandle):
        raise InvalidCandleValueError("Candle must be a ProviderCandle")

    # Validate the supplied database series identifier.
    _validate_series_id(series_id)

    # Resolve the supported timeframe.
    try:
        timeframe = Timeframe(timeframe)

    except (TypeError, ValueError) as exc:
        raise InvalidCandleValueError(
            f"Unsupported candle timeframe: {timeframe}"
        ) from exc

    # Normalize the timestamp and enforce timeframe alignment.
    open_time = normalize_timestamp(
        candle.open_time,
        timeframe=timeframe,
    )

    # Construct a database-compatible candle without modifying
    # the original provider object.
    return CandleInput(
        series_id=series_id,
        timeframe=timeframe.value,
        open_time=open_time,
        open=normalize_price(
            candle.open,
            field_name="open",
        ),
        high=normalize_price(
            candle.high,
            field_name="high",
        ),
        low=normalize_price(
            candle.low,
            field_name="low",
        ),
        close=normalize_price(
            candle.close,
            field_name="close",
        ),
        volume=normalize_volume(candle.volume),
        is_complete=candle.is_complete,
    )
