"""Unit tests for technical analysis warm-up planning."""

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
    IndicatorConfig,
    MACDConfig,
    RSIConfig,
    SMAConfig,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidIndicatorConfigError,
)
from app.technical_analysis.validation import (
    MAX_WARMUP_CANDLES,
    validate_analysis_inputs,
)
from app.technical_analysis.warmup import (
    build_warmup_plan,
    get_minimum_candles,
    get_warmup_candles,
    select_calculation_window,
)

BASE_TIME = datetime(
    2026,
    11,
    16,
    10,
    tzinfo=timezone.utc,
)


# ============================================================
# Test helpers
# ============================================================


def make_dataset(
    *,
    warmup_count: int,
    output_count: int,
) -> AnalysisDataset:
    """Gumagawa ng synthetic historical dataset para sa tests."""

    calculation_start = BASE_TIME - timedelta(hours=warmup_count)

    candles = tuple(
        AnalysisCandle(
            series_id=1,
            timeframe=Timeframe.H1,
            open_time=(calculation_start + timedelta(hours=index)),
            open=Decimal("100"),
            high=Decimal("105"),
            low=Decimal("95"),
            close=Decimal("102"),
            is_complete=True,
            revision_number=1,
        )
        for index in range(warmup_count + output_count)
    )

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.H1,
        candles=candles,
    )


def make_spec(
    configs: tuple[IndicatorConfig, ...],
    *,
    output_count: int = 200,
) -> AnalysisSpec:
    """Gumagawa ng valid analysis specification para sa tests."""

    end = BASE_TIME + timedelta(hours=output_count)

    return AnalysisSpec(
        start=BASE_TIME,
        end=end,
        as_of=end,
        indicators=configs,
    )


# ============================================================
# Minimum historical requirements
# ============================================================


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (SMAConfig(), 20),
        (EMAConfig(), 20),
        (RSIConfig(), 15),
        (MACDConfig(), 34),
        (ATRConfig(), 14),
        (SMAConfig(period=5), 5),
        (EMAConfig(period=200), 200),
        (RSIConfig(period=10), 11),
        (
            MACDConfig(
                fast_period=5,
                slow_period=15,
                signal_period=3,
            ),
            17,
        ),
        (ATRConfig(period=30), 30),
    ],
)
def test_minimum_candle_requirement(
    config: IndicatorConfig,
    expected: int,
) -> None:
    """Sinisigurong tama ang mathematical minimum ng indicators."""

    assert get_minimum_candles(config) == expected


# ============================================================
# Recommended warm-up requirements
# ============================================================


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (SMAConfig(), 19),
        (EMAConfig(), 100),
        (RSIConfig(), 140),
        (MACDConfig(), 175),
        (ATRConfig(), 140),
        (SMAConfig(period=5), 4),
        (EMAConfig(period=200), 1000),
        (RSIConfig(period=10), 100),
        (
            MACDConfig(
                fast_period=5,
                slow_period=15,
                signal_period=3,
            ),
            90,
        ),
        (ATRConfig(period=30), 300),
    ],
)
def test_warmup_candle_requirement(
    config: IndicatorConfig,
    expected: int,
) -> None:
    """Sinisigurong nasusunod ang approved warm-up formulas."""

    assert get_warmup_candles(config) == expected


def test_invalid_configuration_is_rejected() -> None:
    """Sinisigurong validated muna ang indicator configuration."""

    config = EMAConfig(period=0)

    with pytest.raises(InvalidIndicatorConfigError):
        get_warmup_candles(config)

    with pytest.raises(InvalidIndicatorConfigError):
        get_minimum_candles(config)


# ============================================================
# Shared warm-up planning
# ============================================================


def test_default_shared_warmup_plan() -> None:
    """Sinisigurong maximum requirement ang ginagamit sa retrieval."""

    plan = build_warmup_plan(
        (
            SMAConfig(),
            EMAConfig(),
            RSIConfig(),
            MACDConfig(),
            ATRConfig(),
        )
    )

    assert plan.shared_warmup_candles == 175
    assert len(plan.requirements) == 5


def test_warmup_plan_preserves_individual_requirements() -> None:
    """Sinisigurong preserved ang requirements ng bawat indicator."""

    plan = build_warmup_plan(
        (
            EMAConfig(period=20),
            EMAConfig(period=200),
            RSIConfig(),
        )
    )

    requirements = {
        requirement.indicator_id: requirement for requirement in plan.requirements
    }

    assert plan.shared_warmup_candles == 1000

    assert requirements["ema_20"].warmup_candles == 100

    assert requirements["ema_200"].minimum_candles == 200
    assert requirements["ema_200"].warmup_candles == 1000

    assert requirements["rsi_14"].minimum_candles == 15
    assert requirements["rsi_14"].warmup_candles == 140


def test_single_indicator_warmup_plan() -> None:
    """Sinisigurong supported ang single indicator request."""

    plan = build_warmup_plan((SMAConfig(period=20),))

    assert plan.shared_warmup_candles == 19
    assert len(plan.requirements) == 1


def test_maximum_warmup_boundary_is_accepted() -> None:
    """Sinisigurong allowed ang exact maximum warm-up requirement."""

    plan = build_warmup_plan(
        (
            RSIConfig(period=500),
            ATRConfig(period=500),
        )
    )

    assert plan.shared_warmup_candles == MAX_WARMUP_CANDLES


def test_empty_warmup_plan_is_rejected() -> None:
    """Sinisigurong hindi accepted ang empty indicator request."""

    with pytest.raises(InvalidIndicatorConfigError):
        build_warmup_plan(())


def test_duplicate_configurations_are_rejected() -> None:
    """Sinisigurong walang duplicate requirements."""

    with pytest.raises(InvalidIndicatorConfigError):
        build_warmup_plan(
            (
                EMAConfig(period=20),
                EMAConfig(period=20),
            )
        )


def test_configuration_limit_is_enforced() -> None:
    """Sinisigurong bounded ang bilang ng requested indicators."""

    configs = tuple(EMAConfig(period=period) for period in range(2, 13))

    with pytest.raises(AnalysisLimitExceededError):
        build_warmup_plan(configs)


# ============================================================
# Independent calculation windows
# ============================================================


def test_calculation_window_uses_own_warmup_requirement() -> None:
    """Sinisigurong sariling warm-up lamang ang ginagamit ng EMA."""

    config = EMAConfig(period=20)

    dataset = make_dataset(
        warmup_count=175,
        output_count=200,
    )

    spec = make_spec((config, MACDConfig()))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.warmup_requested == 100
    assert window.warmup_used == 100

    assert len(window.candles) == 300
    assert window.output_count == 200

    assert window.warmup_satisfied is True

    assert window.candles[0].open_time == (BASE_TIME - timedelta(hours=100))

    assert window.output_candles[0].open_time == BASE_TIME

    assert window.output_candles == dataset.candles[175:]


def test_sma_window_uses_exact_preceding_history() -> None:
    """Sinisigurong N - 1 preceding candles lamang ang SMA."""

    config = SMAConfig(period=20)

    dataset = make_dataset(
        warmup_count=175,
        output_count=200,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.warmup_requested == 19
    assert window.warmup_used == 19
    assert len(window.candles) == 219
    assert window.output_count == 200
    assert window.warmup_satisfied is True


def test_exact_warmup_history_is_accepted() -> None:
    """Sinisigurong supported ang exact required warm-up."""

    config = EMAConfig(period=20)

    dataset = make_dataset(
        warmup_count=100,
        output_count=200,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.candles == dataset.candles
    assert window.warmup_used == 100
    assert window.warmup_satisfied is True


def test_insufficient_warmup_history_is_preserved() -> None:
    """Sinisigurong actual available history lamang ang ginagamit."""

    config = EMAConfig(period=20)

    dataset = make_dataset(
        warmup_count=50,
        output_count=200,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.warmup_requested == 100
    assert window.warmup_used == 50

    assert len(window.candles) == 250
    assert window.output_count == 200

    assert window.warmup_satisfied is False


def test_no_preceding_history_is_supported() -> None:
    """Sinisigurong supported ang output na walang warm-up candles."""

    config = EMAConfig(period=20)

    dataset = make_dataset(
        warmup_count=0,
        output_count=200,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.warmup_requested == 100
    assert window.warmup_used == 0

    assert len(window.candles) == 200
    assert window.output_count == 200
    assert window.warmup_satisfied is False


def test_empty_dataset_produces_empty_window() -> None:
    """Sinisigurong safe ang calculation window kapag walang data."""

    config = EMAConfig()

    dataset = make_dataset(
        warmup_count=0,
        output_count=0,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.candles == ()
    assert window.output_candles == ()
    assert window.output_count == 0
    assert window.warmup_used == 0


def test_warmup_only_dataset_produces_no_output() -> None:
    """Sinisigurong walang calculation kapag walang output candles."""

    config = EMAConfig()

    dataset = make_dataset(
        warmup_count=100,
        output_count=0,
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.candles == ()
    assert window.output_count == 0
    assert window.warmup_used == 0


def test_gap_does_not_create_artificial_warmup_candles() -> None:
    """Sinisigurong actual observations ang binibilang sa warm-up."""

    config = EMAConfig()

    original = make_dataset(
        warmup_count=100,
        output_count=200,
    )

    # Magtanggal ng isang preceding candle para gumawa ng gap.
    dataset = AnalysisDataset(
        series_id=original.series_id,
        timeframe=original.timeframe,
        candles=(original.candles[:50] + original.candles[51:]),
    )

    spec = make_spec((config,))

    validate_analysis_inputs(dataset, spec)

    window = select_calculation_window(
        dataset,
        spec,
        config,
    )

    assert window.warmup_used == 99
    assert window.output_count == 200
    assert len(window.candles) == 299
    assert window.warmup_satisfied is False


# ============================================================
# Indicator independence
# ============================================================


def test_unrelated_indicator_does_not_change_ema_window() -> None:
    """Sinisigurong independent ang EMA calculation history."""

    ema = EMAConfig(period=20)

    single_dataset = make_dataset(
        warmup_count=100,
        output_count=200,
    )

    shared_dataset = make_dataset(
        warmup_count=175,
        output_count=200,
    )

    single_spec = make_spec((ema,))

    shared_spec = make_spec((ema, MACDConfig()))

    validate_analysis_inputs(
        single_dataset,
        single_spec,
    )

    validate_analysis_inputs(
        shared_dataset,
        shared_spec,
    )

    single_window = select_calculation_window(
        single_dataset,
        single_spec,
        ema,
    )

    shared_window = select_calculation_window(
        shared_dataset,
        shared_spec,
        ema,
    )

    assert single_window == shared_window

    assert single_window.warmup_used == 100
    assert shared_window.warmup_used == 100

    assert single_window.output_count == 200
    assert shared_window.output_count == 200
