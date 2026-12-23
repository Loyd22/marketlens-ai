"""Historical warm-up planning for technical indicators."""

from bisect import bisect_left
from dataclasses import dataclass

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
    InvalidIndicatorConfigError,
)
from app.technical_analysis.validation import (
    MAX_WARMUP_CANDLES,
    validate_indicator_config,
    validate_indicator_configs,
)

# ============================================================
# Warm-up contracts
# ============================================================


@dataclass(frozen=True, slots=True)
class WarmupRequirement:
    """Nagtatala ng historical requirements ng isang indicator."""

    indicator_id: str

    minimum_candles: int
    warmup_candles: int


@dataclass(frozen=True, slots=True)
class WarmupPlan:
    """Pinagsamang historical requirements ng requested indicators."""

    requirements: tuple[WarmupRequirement, ...]

    shared_warmup_candles: int


@dataclass(frozen=True, slots=True)
class CalculationWindow:
    """Historical candles na gagamitin ng isang indicator."""

    candles: tuple[AnalysisCandle, ...]

    warmup_requested: int
    warmup_used: int

    @property
    def output_candles(self) -> tuple[AnalysisCandle, ...]:
        """Ibinabalik lamang ang candles para sa requested output."""

        return self.candles[self.warmup_used :]

    @property
    def output_count(self) -> int:
        """Ibinabalik ang bilang ng requested output candles."""

        return len(self.candles) - self.warmup_used

    @property
    def warmup_satisfied(self) -> bool:
        """Sinusuri kung sapat ang recommended warm-up history."""

        return self.warmup_used >= self.warmup_requested


# ============================================================
# Minimum mathematical history
# ============================================================


def get_minimum_candles(
    config: IndicatorConfig,
) -> int:
    """Kinukuha ang minimum candles para magkaroon ng valid result."""

    validate_indicator_config(config)

    if isinstance(config, (SMAConfig, EMAConfig, ATRConfig)):
        return config.period

    if isinstance(config, RSIConfig):
        # Kailangan ng N + 1 candles para sa N price changes.
        return config.period + 1

    if isinstance(config, MACDConfig):
        # Minimum para maging available ang lahat ng MACD outputs.
        return config.slow_period + config.signal_period - 1

    raise InvalidIndicatorConfigError("Unsupported indicator configuration")


# ============================================================
# Recommended warm-up history
# ============================================================


def get_warmup_candles(
    config: IndicatorConfig,
) -> int:
    """Kinukuha ang recommended preceding warm-up candle count."""

    validate_indicator_config(config)

    if isinstance(config, SMAConfig):
        return config.period - 1

    if isinstance(config, EMAConfig):
        return config.period * 5

    if isinstance(config, (RSIConfig, ATRConfig)):
        return config.period * 10

    if isinstance(config, MACDConfig):
        return 5 * (config.slow_period + config.signal_period)

    raise InvalidIndicatorConfigError("Unsupported indicator configuration")


# ============================================================
# Shared warm-up planning
# ============================================================


def build_warmup_plan(
    configs: tuple[IndicatorConfig, ...],
) -> WarmupPlan:
    """Gumagawa ng combined warm-up plan para sa lahat ng indicators."""

    validate_indicator_configs(configs)

    requirements = tuple(
        WarmupRequirement(
            indicator_id=get_indicator_id(config),
            minimum_candles=get_minimum_candles(config),
            warmup_candles=get_warmup_candles(config),
        )
        for config in configs
    )

    # Pinakamalaking requirement lamang ang kailangang i-retrieve.
    shared_warmup_candles = max(
        requirement.warmup_candles for requirement in requirements
    )

    if shared_warmup_candles > MAX_WARMUP_CANDLES:
        raise AnalysisLimitExceededError("Maximum warm-up candle limit exceeded")

    return WarmupPlan(
        requirements=requirements,
        shared_warmup_candles=shared_warmup_candles,
    )


# ============================================================
# Independent calculation windows
# ============================================================


def select_calculation_window(
    dataset: AnalysisDataset,
    spec: AnalysisSpec,
    config: IndicatorConfig,
) -> CalculationWindow:
    """Pinipili ang sariling warm-up at output candles ng indicator.

    Dapat validated na ang dataset at spec bago tawagin ito.
    Gamitin muna ang validate_analysis_inputs() sa engine.
    """

    warmup_requested = get_warmup_candles(config)

    candles = dataset.candles

    # Hanapin ang unang candle sa requested output range.
    output_start_index = bisect_left(
        candles,
        spec.start,
        key=lambda candle: candle.open_time,
    )

    # Walang kailangang i-calculate kapag walang output candles.
    if output_start_index == len(candles):
        return CalculationWindow(
            candles=(),
            warmup_requested=warmup_requested,
            warmup_used=0,
        )

    # Kunin lamang ang preceding history na kailangan ng indicator.
    calculation_start_index = max(
        0,
        output_start_index - warmup_requested,
    )

    calculation_candles = candles[calculation_start_index:]

    warmup_used = output_start_index - calculation_start_index

    return CalculationWindow(
        candles=calculation_candles,
        warmup_requested=warmup_requested,
        warmup_used=warmup_used,
    )
