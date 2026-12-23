"""Unit tests for technical analysis input validation."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    ATRConfig,
    EMAConfig,
    MACDConfig,
    RSIConfig,
    SMAConfig,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)
from app.technical_analysis.validation import (
    MAX_INPUT_CANDLES,
    MAX_OUTPUT_CANDLES,
    MAX_WARMUP_CANDLES,
    get_timeframe_duration,
    validate_analysis_inputs,
    validate_analysis_spec,
    validate_candle,
    validate_dataset,
    validate_finite_values,
    validate_indicator_config,
    validate_indicator_configs,
)

BASE_TIME = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)


# ============================================================
# Test helpers and fixtures
# ============================================================


def make_candle(
    open_time: datetime = BASE_TIME,
    *,
    series_id: int = 1,
    timeframe: Timeframe = Timeframe.H1,
) -> AnalysisCandle:
    """Gumagawa ng valid synthetic candle para sa tests."""

    return AnalysisCandle(
        series_id=series_id,
        timeframe=timeframe,
        open_time=open_time,
        open=Decimal("100"),
        high=Decimal("105"),
        low=Decimal("95"),
        close=Decimal("102"),
        is_complete=True,
        revision_number=1,
    )


def make_dataset(
    candles: tuple[AnalysisCandle, ...],
) -> AnalysisDataset:
    """Gumagawa ng historical dataset para sa H1 tests."""

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.H1,
        candles=candles,
    )


@pytest.fixture
def spec() -> AnalysisSpec:
    """Gumagawa ng valid two-hour analysis specification."""

    return AnalysisSpec(
        start=BASE_TIME,
        end=BASE_TIME + timedelta(hours=2),
        as_of=BASE_TIME + timedelta(hours=2),
        indicators=(EMAConfig(), RSIConfig()),
    )


# ============================================================
# Timeframe tests
# ============================================================


@pytest.mark.parametrize(
    ("timeframe", "expected_seconds"),
    [
        (Timeframe.M1, 60),
        (Timeframe.M5, 300),
        (Timeframe.M15, 900),
        (Timeframe.H1, 3600),
        (Timeframe.H4, 14400),
        (Timeframe.D1, 86400),
    ],
)
def test_timeframe_duration(
    timeframe: Timeframe,
    expected_seconds: int,
) -> None:
    """Sinisigurong tama ang duration ng supported timeframes."""

    assert get_timeframe_duration(timeframe).total_seconds() == expected_seconds


def test_invalid_timeframe_is_rejected() -> None:
    """Sinisigurong rejected ang unsupported timeframe."""

    with pytest.raises(InvalidAnalysisInputError):
        get_timeframe_duration("H2")


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_timeframe_alignment(timeframe: Timeframe) -> None:
    """Sinusuri ang candle alignment para sa bawat timeframe."""

    midnight = BASE_TIME.replace(hour=0)

    candle = make_candle(
        midnight,
        timeframe=timeframe,
    )

    validate_candle(candle)

    invalid_candle = replace(
        candle,
        open_time=midnight + timedelta(seconds=1),
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(invalid_candle)


# ============================================================
# Individual candle validation
# ============================================================


def test_valid_candle_is_accepted() -> None:
    """Sinisigurong accepted ang valid historical candle."""

    validate_candle(make_candle())


@pytest.mark.parametrize(
    "series_id",
    [0, -1, True, 1.5, 2**63],
)
def test_invalid_series_id_is_rejected(series_id) -> None:
    """Sinisigurong rejected ang invalid series identifiers."""

    candle = replace(
        make_candle(),
        series_id=series_id,
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


@pytest.mark.parametrize(
    "price",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("1e999"),
        Decimal("1e-999"),
        102.0,
        "102",
    ],
)
def test_invalid_price_is_rejected(price) -> None:
    """Sinisigurong rejected ang invalid financial prices."""

    candle = replace(
        make_candle(),
        close=price,
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("high", Decimal("99")),
        ("low", Decimal("103")),
        ("open", Decimal("110")),
        ("close", Decimal("90")),
    ],
)
def test_invalid_ohlc_is_rejected(field: str, value: Decimal) -> None:
    """Sinisigurong rejected ang invalid OHLC relationships."""

    candle = replace(
        make_candle(),
        **{field: value},
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


def test_flat_candle_is_accepted() -> None:
    """Sinisigurong allowed ang candle na walang price movement."""

    candle = replace(
        make_candle(),
        open=Decimal("100"),
        high=Decimal("100"),
        low=Decimal("100"),
        close=Decimal("100"),
    )

    validate_candle(candle)


def test_incomplete_candle_is_rejected() -> None:
    """Sinisigurong complete candles lamang ang accepted."""

    candle = replace(
        make_candle(),
        is_complete=False,
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


@pytest.mark.parametrize(
    "timestamp",
    [
        BASE_TIME.replace(tzinfo=None),
        BASE_TIME.astimezone(timezone(timedelta(hours=8))),
        BASE_TIME + timedelta(minutes=1),
        BASE_TIME + timedelta(microseconds=1),
    ],
)
def test_invalid_timestamp_is_rejected(
    timestamp: datetime,
) -> None:
    """Sinisigurong rejected ang invalid candle timestamps."""

    candle = replace(
        make_candle(),
        open_time=timestamp,
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


@pytest.mark.parametrize(
    "revision",
    [0, -1, True, 1.5],
)
def test_invalid_revision_is_rejected(revision) -> None:
    """Sinisigurong positive integer ang candle revision."""

    candle = replace(
        make_candle(),
        revision_number=revision,
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_candle(candle)


# ============================================================
# Dataset validation
# ============================================================


def test_valid_dataset_is_accepted() -> None:
    """Sinisigurong accepted ang valid chronological dataset."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME),
            make_candle(BASE_TIME + timedelta(hours=1)),
        )
    )

    validate_dataset(dataset)


def test_empty_dataset_is_accepted() -> None:
    """Sinisigurong valid condition ang walang historical data."""

    validate_dataset(make_dataset(()))


def test_mixed_series_is_rejected() -> None:
    """Sinisigurong hindi napaghahalo ang financial series."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME, series_id=1),
            make_candle(
                BASE_TIME + timedelta(hours=1),
                series_id=2,
            ),
        )
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_dataset(dataset)


def test_mixed_timeframes_are_rejected() -> None:
    """Sinisigurong hindi napaghahalo ang timeframes."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME),
            make_candle(
                BASE_TIME + timedelta(hours=1),
                timeframe=Timeframe.M15,
            ),
        )
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_dataset(dataset)


def test_duplicate_timestamps_are_rejected() -> None:
    """Sinisigurong unique ang candle timestamps."""

    candle = make_candle()

    dataset = make_dataset((candle, candle))

    with pytest.raises(InvalidAnalysisInputError):
        validate_dataset(dataset)


def test_unordered_timestamps_are_rejected() -> None:
    """Sinisigurong chronological ang candle sequence."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME + timedelta(hours=1)),
            make_candle(BASE_TIME),
        )
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_dataset(dataset)


def test_timestamp_gap_is_not_rejected() -> None:
    """Sinisigurong hindi automatic error ang historical gap."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME),
            make_candle(BASE_TIME + timedelta(hours=3)),
        )
    )

    validate_dataset(dataset)


def test_dataset_limit_is_enforced() -> None:
    """Sinisigurong bounded ang maximum input dataset."""

    dataset = make_dataset((make_candle(),) * (MAX_INPUT_CANDLES + 1))

    with pytest.raises(AnalysisLimitExceededError):
        validate_dataset(dataset)


# ============================================================
# Indicator configuration validation
# ============================================================


@pytest.mark.parametrize(
    "config",
    [
        SMAConfig(),
        EMAConfig(),
        RSIConfig(),
        ATRConfig(),
        MACDConfig(),
        SMAConfig(period=2),
        EMAConfig(period=500),
        MACDConfig(
            fast_period=2,
            slow_period=500,
            signal_period=200,
        ),
    ],
)
def test_valid_indicator_configuration(config) -> None:
    """Sinisigurong accepted ang valid indicator parameters."""

    validate_indicator_config(config)


@pytest.mark.parametrize(
    "period",
    [0, 1, -1, 501, True, 20.5, "20"],
)
@pytest.mark.parametrize(
    "config_type",
    [SMAConfig, EMAConfig, RSIConfig, ATRConfig],
)
def test_invalid_single_period_configuration(
    config_type,
    period,
) -> None:
    """Sinisigurong validated ang lahat ng single-period indicators."""

    with pytest.raises(InvalidIndicatorConfigError):
        validate_indicator_config(config_type(period=period))


@pytest.mark.parametrize(
    "config",
    [
        MACDConfig(fast_period=1),
        MACDConfig(fast_period=26),
        MACDConfig(fast_period=30),
        MACDConfig(slow_period=501),
        MACDConfig(signal_period=1),
        MACDConfig(signal_period=201),
        MACDConfig(signal_period=True),
    ],
)
def test_invalid_macd_configuration(config: MACDConfig) -> None:
    """Sinisigurong valid ang MACD periods at relationships."""

    with pytest.raises(InvalidIndicatorConfigError):
        validate_indicator_config(config)


def test_unsupported_indicator_config_is_rejected() -> None:
    """Sinisigurong rejected ang unknown configuration objects."""

    with pytest.raises(InvalidIndicatorConfigError):
        validate_indicator_config(object())


def test_distinct_indicator_configurations_are_accepted() -> None:
    """Sinisigurong allowed ang multiple periods ng same indicator."""

    validate_indicator_configs(
        (
            EMAConfig(period=20),
            EMAConfig(period=50),
            EMAConfig(period=200),
        )
    )


def test_duplicate_indicator_configurations_are_rejected() -> None:
    """Sinisigurong walang duplicate indicator identifiers."""

    with pytest.raises(InvalidIndicatorConfigError):
        validate_indicator_configs(
            (
                EMAConfig(period=20),
                EMAConfig(period=20),
            )
        )


def test_empty_indicator_configuration_is_rejected() -> None:
    """Sinisigurong may requested numerical indicator."""

    with pytest.raises(InvalidIndicatorConfigError):
        validate_indicator_configs(())


def test_indicator_configuration_limit_is_enforced() -> None:
    """Sinisigurong maximum ten indicators lamang ang allowed."""

    configs = tuple(EMAConfig(period=period) for period in range(2, 13))

    with pytest.raises(AnalysisLimitExceededError):
        validate_indicator_configs(configs)


# ============================================================
# Analysis specification validation
# ============================================================


def test_valid_analysis_spec(spec: AnalysisSpec) -> None:
    """Sinisigurong accepted ang valid analysis boundaries."""

    validate_analysis_spec(
        spec,
        timeframe=Timeframe.H1,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"end": BASE_TIME},
        {"end": BASE_TIME - timedelta(hours=1)},
        {"start": BASE_TIME + timedelta(minutes=1)},
        {"end": BASE_TIME + timedelta(hours=2, minutes=1)},
        {"start": BASE_TIME.replace(tzinfo=None)},
        {"as_of": BASE_TIME - timedelta(hours=1)},
        {"as_of": BASE_TIME + timedelta(hours=3)},
    ],
)
def test_invalid_analysis_spec_is_rejected(
    spec: AnalysisSpec,
    changes: dict,
) -> None:
    """Sinisigurong rejected ang invalid ranges at cutoffs."""

    invalid_spec = replace(spec, **changes)

    with pytest.raises(InvalidAnalysisSpecError):
        validate_analysis_spec(
            invalid_spec,
            timeframe=Timeframe.H1,
        )


def test_mid_candle_cutoff_is_accepted(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong hindi kailangang aligned ang analysis cutoff."""

    updated_spec = replace(
        spec,
        as_of=BASE_TIME + timedelta(hours=1, minutes=30),
    )

    validate_analysis_spec(
        updated_spec,
        timeframe=Timeframe.H1,
    )


# ============================================================
# Combined input validation
# ============================================================


def test_valid_analysis_inputs(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong accepted ang warm-up at output candles."""

    dataset = make_dataset(
        (
            make_candle(BASE_TIME - timedelta(hours=1)),
            make_candle(BASE_TIME),
            make_candle(BASE_TIME + timedelta(hours=1)),
        )
    )

    validate_analysis_inputs(dataset, spec)


def test_empty_analysis_inputs_are_accepted(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong allowed ang valid request na walang data."""

    validate_analysis_inputs(
        make_dataset(()),
        spec,
    )


def test_candle_at_exclusive_end_is_rejected(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong exclusive ang output end timestamp."""

    dataset = make_dataset((make_candle(spec.end),))

    with pytest.raises(InvalidAnalysisInputError):
        validate_analysis_inputs(dataset, spec)


def test_candle_after_analysis_cutoff_is_rejected(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong hindi ginagamit ang future candle information."""

    updated_spec = replace(
        spec,
        as_of=BASE_TIME + timedelta(hours=1, minutes=30),
    )

    dataset = make_dataset(
        (
            make_candle(BASE_TIME),
            make_candle(BASE_TIME + timedelta(hours=1)),
        )
    )

    with pytest.raises(InvalidAnalysisInputError):
        validate_analysis_inputs(dataset, updated_spec)


def test_candle_completed_at_cutoff_is_accepted(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong eligible ang candle na nagsara sa cutoff."""

    updated_spec = replace(
        spec,
        as_of=BASE_TIME + timedelta(hours=1),
    )

    dataset = make_dataset((make_candle(BASE_TIME),))

    validate_analysis_inputs(dataset, updated_spec)


def test_output_candle_limit_is_enforced(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong bounded ang requested output candle count."""

    count = MAX_OUTPUT_CANDLES + 1

    end = BASE_TIME + timedelta(hours=count)

    updated_spec = replace(
        spec,
        end=end,
        as_of=end,
    )

    dataset = make_dataset(
        tuple(make_candle(BASE_TIME + timedelta(hours=index)) for index in range(count))
    )

    with pytest.raises(AnalysisLimitExceededError):
        validate_analysis_inputs(dataset, updated_spec)


def test_warmup_candle_limit_is_enforced(
    spec: AnalysisSpec,
) -> None:
    """Sinisigurong bounded ang preceding historical candle count."""

    count = MAX_WARMUP_CANDLES + 1

    start = BASE_TIME - timedelta(hours=count)

    dataset = make_dataset(
        tuple(make_candle(start + timedelta(hours=index)) for index in range(count))
    )

    with pytest.raises(AnalysisLimitExceededError):
        validate_analysis_inputs(dataset, spec)


# ============================================================
# Numerical output validation
# ============================================================


def test_finite_values_and_none_are_accepted() -> None:
    """Sinisigurong valid ang finite outputs at unavailable values."""

    validate_finite_values((100.0, 0.0, -5.5, None))


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        "100",
        True,
    ],
)
def test_invalid_numerical_output_is_rejected(value) -> None:
    """Sinisigurong rejected ang invalid calculation outputs."""

    with pytest.raises(NumericalCalculationError):
        validate_finite_values((value,))
