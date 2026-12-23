"""Validation rules for technical analysis domain inputs."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal
from math import isfinite
from typing import Final

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    ATRConfig,
    EMAConfig,
    IndicatorConfig,
    MACDConfig,
    RSIConfig,
    SMAConfig,
    get_indicator_id,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
    TechnicalAnalysisError,
)

# ============================================================
# Validation limits
# ============================================================


MAX_SERIES_ID: Final[int] = 9_223_372_036_854_775_807

MIN_INDICATOR_PERIOD: Final[int] = 2
MAX_INDICATOR_PERIOD: Final[int] = 500
MAX_MACD_SIGNAL_PERIOD: Final[int] = 200

MAX_INDICATOR_CONFIGURATIONS: Final[int] = 10

MAX_OUTPUT_CANDLES: Final[int] = 2_000
MAX_WARMUP_CANDLES: Final[int] = 5_000
MAX_INPUT_CANDLES: Final[int] = 7_000


# Fixed UTC timeframe policy na ginagamit ng MarketLens.
_TIMEFRAME_DURATIONS: Final[dict[Timeframe, timedelta]] = {
    Timeframe.M1: timedelta(minutes=1),
    Timeframe.M5: timedelta(minutes=5),
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


# ============================================================
# Shared validation helpers
# ============================================================


def get_timeframe_duration(timeframe: Timeframe) -> timedelta:
    """Ibinabalik ang fixed duration ng isang supported timeframe."""

    if not isinstance(timeframe, Timeframe):
        raise InvalidAnalysisInputError("Unsupported analysis timeframe")

    return _TIMEFRAME_DURATIONS[timeframe]


def _validate_series_id(series_id: int) -> None:
    """Sinisigurong valid ang financial series identifier."""

    if type(series_id) is not int:
        raise InvalidAnalysisInputError("series_id must be an integer")

    if not 1 <= series_id <= MAX_SERIES_ID:
        raise InvalidAnalysisInputError("series_id is outside the supported range")


def _validate_utc_datetime(
    value: datetime,
    *,
    field_name: str,
    error_type: type[TechnicalAnalysisError],
) -> None:
    """Sinisigurong timezone-aware at UTC ang timestamp."""

    if not isinstance(value, datetime):
        raise error_type(f"{field_name} must be a datetime")

    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise error_type(f"{field_name} must be timezone-aware and in UTC")


def _validate_timestamp_alignment(
    value: datetime,
    *,
    timeframe: Timeframe,
    field_name: str,
    error_type: type[TechnicalAnalysisError],
) -> None:
    """Sinisigurong aligned ang timestamp sa candle timeframe."""

    duration = get_timeframe_duration(timeframe)

    seconds_since_midnight = value.hour * 3600 + value.minute * 60 + value.second

    if (
        value.microsecond != 0
        or seconds_since_midnight % int(duration.total_seconds()) != 0
    ):
        raise error_type(
            f"{field_name} is not aligned with timeframe {timeframe.value}"
        )


def _validate_price(
    value: Decimal,
    *,
    field_name: str,
) -> None:
    """Sinisigurong positive, finite at ligtas i-convert ang price."""

    if not isinstance(value, Decimal):
        raise InvalidAnalysisInputError(f"{field_name} must be a Decimal")

    if not value.is_finite():
        raise InvalidAnalysisInputError(f"{field_name} must be finite")

    if value <= 0:
        raise InvalidAnalysisInputError(f"{field_name} must be positive")

    try:
        converted = float(value)
    except (OverflowError, ValueError) as exc:
        raise InvalidAnalysisInputError(
            f"{field_name} cannot be converted safely to float"
        ) from exc

    # Reject float overflow at underflow patungong zero.
    if not isfinite(converted) or converted <= 0.0:
        raise InvalidAnalysisInputError(
            f"{field_name} is outside the supported float range"
        )


def _validate_period(
    period: int,
    *,
    field_name: str,
    maximum: int = MAX_INDICATOR_PERIOD,
) -> None:
    """Sinisigurong integer at nasa allowed range ang period."""

    # Hindi tinatanggap ang bool kahit subclass ito ng int.
    if type(period) is not int:
        raise InvalidIndicatorConfigError(f"{field_name} must be an integer")

    if not MIN_INDICATOR_PERIOD <= period <= maximum:
        raise InvalidIndicatorConfigError(
            f"{field_name} must be between {MIN_INDICATOR_PERIOD} and {maximum}"
        )


# ============================================================
# Candle validation
# ============================================================


def validate_candle(candle: AnalysisCandle) -> None:
    """Vina-validate ang financial properties ng isang candle."""

    if not isinstance(candle, AnalysisCandle):
        raise InvalidAnalysisInputError("Expected an AnalysisCandle")

    _validate_series_id(candle.series_id)

    get_timeframe_duration(candle.timeframe)

    _validate_utc_datetime(
        candle.open_time,
        field_name="open_time",
        error_type=InvalidAnalysisInputError,
    )

    _validate_timestamp_alignment(
        candle.open_time,
        timeframe=candle.timeframe,
        field_name="open_time",
        error_type=InvalidAnalysisInputError,
    )

    # Complete historical candles lamang ang allowed.
    if candle.is_complete is not True:
        raise InvalidAnalysisInputError("Incomplete candles are not allowed")

    _validate_price(candle.open, field_name="open")
    _validate_price(candle.high, field_name="high")
    _validate_price(candle.low, field_name="low")
    _validate_price(candle.close, field_name="close")

    # Gamitin ang original Decimal values sa OHLC comparisons.
    if candle.high < max(
        candle.open,
        candle.close,
        candle.low,
    ):
        raise InvalidAnalysisInputError("high must be the highest candle price")

    if candle.low > min(candle.open, candle.close):
        raise InvalidAnalysisInputError("low must be the lowest candle price")

    # Validate ang optional canonical candle revision number.
    if candle.revision_number is not None:
        if type(candle.revision_number) is not int or candle.revision_number < 1:
            raise InvalidAnalysisInputError(
                "revision_number must be a positive integer"
            )


# ============================================================
# Dataset validation
# ============================================================


def validate_dataset(dataset: AnalysisDataset) -> None:
    """Vina-validate ang buong historical candle collection."""

    if not isinstance(dataset, AnalysisDataset):
        raise InvalidAnalysisInputError("Expected an AnalysisDataset")

    _validate_series_id(dataset.series_id)

    get_timeframe_duration(dataset.timeframe)

    if not isinstance(dataset.candles, tuple):
        raise InvalidAnalysisInputError("Dataset candles must be a tuple")

    if len(dataset.candles) > MAX_INPUT_CANDLES:
        raise AnalysisLimitExceededError(
            "Analysis dataset exceeds maximum input candles"
        )

    previous_open_time: datetime | None = None

    for candle in dataset.candles:
        validate_candle(candle)

        # Hindi maaaring paghaluin ang magkaibang financial series.
        if candle.series_id != dataset.series_id:
            raise InvalidAnalysisInputError("Dataset contains mixed financial series")

        # Hindi maaaring paghaluin ang magkaibang timeframes.
        if candle.timeframe is not dataset.timeframe:
            raise InvalidAnalysisInputError("Dataset contains mixed timeframes")

        # Reject duplicate at incorrectly ordered timestamps.
        if previous_open_time is not None and candle.open_time <= previous_open_time:
            raise InvalidAnalysisInputError(
                "Candle timestamps must be unique and strictly increasing"
            )

        previous_open_time = candle.open_time


# ============================================================
# Indicator configuration validation
# ============================================================


def validate_indicator_config(
    config: IndicatorConfig,
) -> None:
    """Vina-validate ang mathematical parameters ng indicator."""

    if isinstance(
        config,
        (SMAConfig, EMAConfig, RSIConfig, ATRConfig),
    ):
        _validate_period(
            config.period,
            field_name="period",
        )
        return

    if isinstance(config, MACDConfig):
        _validate_period(
            config.fast_period,
            field_name="fast_period",
        )

        _validate_period(
            config.slow_period,
            field_name="slow_period",
        )

        _validate_period(
            config.signal_period,
            field_name="signal_period",
            maximum=MAX_MACD_SIGNAL_PERIOD,
        )

        if config.fast_period >= config.slow_period:
            raise InvalidIndicatorConfigError(
                "MACD fast_period must be less than slow_period"
            )

        return

    raise InvalidIndicatorConfigError("Unsupported indicator configuration")


def validate_indicator_configs(
    configs: tuple[IndicatorConfig, ...],
) -> None:
    """Vina-validate ang indicator collection at duplicate configs."""

    if not isinstance(configs, tuple):
        raise InvalidIndicatorConfigError("Indicator configurations must be a tuple")

    if not configs:
        raise InvalidIndicatorConfigError(
            "At least one numerical indicator is required"
        )

    if len(configs) > MAX_INDICATOR_CONFIGURATIONS:
        raise AnalysisLimitExceededError("Too many indicator configurations")

    seen: set[str] = set()

    for config in configs:
        validate_indicator_config(config)

        indicator_id = get_indicator_id(config)

        if indicator_id in seen:
            raise InvalidIndicatorConfigError(
                f"Duplicate indicator configuration: {indicator_id}"
            )

        seen.add(indicator_id)


def validate_analysis_selection(
    configs: tuple[IndicatorConfig, ...],
    *,
    market_structure: bool,
) -> None:
    """Sinisiguro na may valid na requested analysis component."""

    if type(market_structure) is not bool:
        raise InvalidAnalysisSpecError("market_structure must be a boolean.")

    # Allowed ang structure-only request.
    if market_structure and isinstance(configs, tuple) and not configs:
        return

    # Existing validation para sa numerical indicators.
    validate_indicator_configs(configs)


# ============================================================
# Analysis specification validation
# ============================================================


def validate_analysis_spec(
    spec: AnalysisSpec,
    *,
    timeframe: Timeframe,
) -> None:
    """Vina-validate ang output range, cutoff at requested indicators."""

    if not isinstance(spec, AnalysisSpec):
        raise InvalidAnalysisSpecError("Expected an AnalysisSpec")

    get_timeframe_duration(timeframe)

    # Lahat ng analysis timestamps ay dapat nasa UTC.
    for field_name, value in (
        ("start", spec.start),
        ("end", spec.end),
        ("as_of", spec.as_of),
    ):
        _validate_utc_datetime(
            value,
            field_name=field_name,
            error_type=InvalidAnalysisSpecError,
        )

    if spec.start >= spec.end:
        raise InvalidAnalysisSpecError("start must be earlier than end")

    # Aligned boundaries para sa half-open output range.
    _validate_timestamp_alignment(
        spec.start,
        timeframe=timeframe,
        field_name="start",
        error_type=InvalidAnalysisSpecError,
    )

    _validate_timestamp_alignment(
        spec.end,
        timeframe=timeframe,
        field_name="end",
        error_type=InvalidAnalysisSpecError,
    )

    # Pwedeng nasa pagitan ng candles ang analysis cutoff.
    if not spec.start <= spec.as_of <= spec.end:
        raise InvalidAnalysisSpecError("as_of must be within the analysis range")

    validate_analysis_selection(
        spec.indicators,
        market_structure=spec.market_structure,
    )


# ============================================================
# Combined analysis validation
# ============================================================


def validate_analysis_inputs(
    dataset: AnalysisDataset,
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong compatible ang dataset at analysis specification."""

    validate_dataset(dataset)

    validate_analysis_spec(
        spec,
        timeframe=dataset.timeframe,
    )

    duration = get_timeframe_duration(dataset.timeframe)

    warmup_count = 0
    output_count = 0

    for candle in dataset.candles:
        # Hindi dapat kasama ang candles sa exclusive end boundary.
        if candle.open_time >= spec.end:
            raise InvalidAnalysisInputError(
                "Dataset contains candles outside the analysis end"
            )

        try:
            available_at = candle.open_time + duration
        except OverflowError as exc:
            raise InvalidAnalysisInputError(
                "Candle completion timestamp is outside the supported datetime range"
            ) from exc

        # Prevent look-ahead bias.
        if available_at > spec.as_of:
            raise InvalidAnalysisInputError(
                "Dataset contains candles that were not complete by the analysis cutoff"
            )

        # Ihiwalay ang warm-up candles sa requested output.
        if candle.open_time < spec.start:
            warmup_count += 1
        else:
            output_count += 1

    if warmup_count > MAX_WARMUP_CANDLES:
        raise AnalysisLimitExceededError("Maximum warm-up candle limit exceeded")

    if output_count > MAX_OUTPUT_CANDLES:
        raise AnalysisLimitExceededError("Maximum output candle limit exceeded")


# ============================================================
# Numerical output validation
# ============================================================


def validate_finite_values(
    values: Iterable[float | None],
) -> None:
    """Sinisigurong finite ang computed numerical indicator outputs."""

    for value in values:
        # Valid ang None kapag insufficient ang historical data.
        if value is None:
            continue

        if not isinstance(value, float) or not isfinite(value):
            raise NumericalCalculationError(
                "Indicator output must be a finite float or None"
            )
