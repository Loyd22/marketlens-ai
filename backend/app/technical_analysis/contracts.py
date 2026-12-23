"""Internal data contracts for the technical analysis engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import ClassVar

from app.market_data.contracts import Timeframe
from app.technical_analysis.exceptions import (
    InvalidIndicatorConfigError,
)

# ============================================================
# Enumerations
# ============================================================


class IndicatorType(StrEnum):
    """Tinutukoy ang supported numerical indicators."""

    SMA = "sma"
    EMA = "ema"
    RSI = "rsi"
    MACD = "macd"
    ATR = "atr"


class AnalysisAvailability(StrEnum):
    """Tinutukoy kung available ang calculation results."""

    AVAILABLE = "available"
    PARTIALLY_AVAILABLE = "partially_available"
    INSUFFICIENT_HISTORY = "insufficient_history"
    NO_DATA = "no_data"


class QualityWarningCode(StrEnum):
    """Tinutukoy ang limitations ng historical data."""

    LIMITED_WARMUP = "limited_warmup"
    SUSPECTED_MISSING_CANDLES = "suspected_missing_candles"
    UNKNOWN_GAP = "unknown_gap"
    COVERAGE_UNVERIFIED = "coverage_unverified"


# ============================================================
# Historical candle contracts
# ============================================================


@dataclass(frozen=True, slots=True)
class AnalysisCandle:
    """Kumakatawan sa isang historical candle para sa analysis."""

    series_id: int
    timeframe: Timeframe
    open_time: datetime

    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    is_complete: bool
    revision_number: int | None = None


@dataclass(frozen=True, slots=True)
class AnalysisDataset:
    """Koleksyon ng candles mula sa iisang series at timeframe."""

    series_id: int
    timeframe: Timeframe
    candles: tuple[AnalysisCandle, ...]


# ============================================================
# Indicator configurations
# ============================================================


@dataclass(frozen=True, slots=True)
class SMAConfig:
    """Naglalaman ng configuration para sa SMA."""

    indicator_type: ClassVar[IndicatorType] = IndicatorType.SMA

    period: int = 20


@dataclass(frozen=True, slots=True)
class EMAConfig:
    """Naglalaman ng configuration para sa EMA."""

    indicator_type: ClassVar[IndicatorType] = IndicatorType.EMA

    period: int = 20


@dataclass(frozen=True, slots=True)
class RSIConfig:
    """Naglalaman ng configuration para sa RSI."""

    indicator_type: ClassVar[IndicatorType] = IndicatorType.RSI

    period: int = 14


@dataclass(frozen=True, slots=True)
class MACDConfig:
    """Naglalaman ng fast, slow at signal periods ng MACD."""

    indicator_type: ClassVar[IndicatorType] = IndicatorType.MACD

    fast_period: int = 12
    slow_period: int = 26
    signal_period: int = 9


@dataclass(frozen=True, slots=True)
class ATRConfig:
    """Naglalaman ng configuration para sa ATR."""

    indicator_type: ClassVar[IndicatorType] = IndicatorType.ATR

    period: int = 14


# Mga configuration na gumagamit ng iisang period.
type SinglePeriodConfig = SMAConfig | EMAConfig | RSIConfig | ATRConfig


# Lahat ng supported numerical indicator configurations.
type IndicatorConfig = SinglePeriodConfig | MACDConfig


def get_indicator_id(config: IndicatorConfig) -> str:
    """Gumagawa ng deterministic ID mula sa indicator configuration."""

    if isinstance(config, MACDConfig):
        return (
            f"{config.indicator_type.value}_"
            f"{config.fast_period}_"
            f"{config.slow_period}_"
            f"{config.signal_period}"
        )

    if isinstance(
        config,
        (SMAConfig, EMAConfig, RSIConfig, ATRConfig),
    ):
        return f"{config.indicator_type.value}_{config.period}"

    raise InvalidIndicatorConfigError("Unsupported indicator configuration")


# ============================================================
# Analysis specification
# ============================================================


@dataclass(frozen=True, slots=True)
class AnalysisSpec:
    """Tinutukoy ang output range, cutoff at requested analysis."""

    start: datetime
    end: datetime
    as_of: datetime

    indicators: tuple[IndicatorConfig, ...]

    market_structure: bool = False


# ============================================================
# Data quality and calculation metadata
# ============================================================


@dataclass(frozen=True, slots=True)
class QualityWarning:
    """Naglalarawan ng data quality issue at affected time range."""

    code: QualityWarningCode
    message: str

    affected_start: datetime | None = None
    affected_end: datetime | None = None


@dataclass(frozen=True, slots=True)
class CalculationMetadata:
    """Nagtatala ng historical context na ginamit sa calculation."""

    calculation_start: datetime | None

    output_start: datetime
    output_end: datetime

    warmup_requested: int
    warmup_used: int
    input_candle_count: int

    calculation_version: str


# ============================================================
# Numerical indicator points
# ============================================================


@dataclass(frozen=True, slots=True)
class IndicatorPoint:
    """Kumakatawan sa isang timestamp-aligned indicator value."""

    open_time: datetime
    available_at: datetime

    value: float | None


@dataclass(frozen=True, slots=True)
class MACDPoint:
    """Kumakatawan sa tatlong numerical outputs ng MACD."""

    open_time: datetime
    available_at: datetime

    macd: float | None
    signal: float | None
    histogram: float | None


# ============================================================
# Individual indicator results
# ============================================================


@dataclass(frozen=True, slots=True)
class IndicatorResult:
    """Koleksyon ng results para sa single-value indicator."""

    config: SinglePeriodConfig
    points: tuple[IndicatorPoint, ...]

    availability: AnalysisAvailability
    metadata: CalculationMetadata

    warnings: tuple[QualityWarning, ...] = ()

    @property
    def indicator_id(self) -> str:
        """Ibinabalik ang unique ID ng indicator configuration."""

        return get_indicator_id(self.config)


@dataclass(frozen=True, slots=True)
class MACDResult:
    """Koleksyon ng MACD, signal at histogram results."""

    config: MACDConfig
    points: tuple[MACDPoint, ...]

    availability: AnalysisAvailability
    metadata: CalculationMetadata

    warnings: tuple[QualityWarning, ...] = ()

    @property
    def indicator_id(self) -> str:
        """Ibinabalik ang unique ID ng MACD configuration."""

        return get_indicator_id(self.config)


# Supported result types ng numerical indicator engine.
type NumericalIndicatorResult = IndicatorResult | MACDResult


# ============================================================
# Complete technical analysis result
# ============================================================


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """Kumakatawan sa buong technical analysis result."""

    series_id: int
    timeframe: Timeframe

    start: datetime
    end: datetime
    as_of: datetime

    indicators: tuple[NumericalIndicatorResult, ...]

    availability: AnalysisAvailability

    warnings: tuple[QualityWarning, ...] = ()

    market_structure: MarketStructureResult | None = None


# ============================================================
# Market structure contracts
# ============================================================


class SwingType(StrEnum):
    """Tinutukoy kung swing high o swing low ang market pivot."""

    HIGH = "high"
    LOW = "low"


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """Kumakatawan sa isang confirmed market swing point."""

    swing_type: SwingType
    price: Decimal

    pivot_open_time: datetime
    confirmed_at: datetime


class SwingClassification(StrEnum):
    """Tinutukoy ang relasyon ng swing sa naunang swing ng parehong type."""

    INITIAL = "initial"

    HIGHER_HIGH = "hh"
    LOWER_HIGH = "lh"

    HIGHER_LOW = "hl"
    LOWER_LOW = "ll"

    EQUAL_HIGH = "equal_high"
    EQUAL_LOW = "equal_low"


@dataclass(frozen=True, slots=True)
class ClassifiedSwingPoint:
    """Kumakatawan sa confirmed swing na mayroon nang classification."""

    point: SwingPoint
    classification: SwingClassification


class MarketStructureDirection(StrEnum):
    """Tinutukoy ang kasalukuyang directional market structure."""

    BULLISH = "bullish"
    BEARISH = "bearish"
    UNDETERMINED = "undetermined"


class LevelType(StrEnum):
    """Tinutukoy kung support o resistance ang candidate level."""

    SUPPORT = "support"
    RESISTANCE = "resistance"


@dataclass(frozen=True, slots=True)
class CandidateLevel:
    """Kumakatawan sa price level mula sa confirmed historical swing."""

    type: LevelType
    price: Decimal

    source_pivot_open_time: datetime
    available_at: datetime


@dataclass(frozen=True, slots=True)
class MarketStructureResult:
    """Kumakatawan sa buong market structure analysis result."""

    direction: MarketStructureDirection
    as_of: datetime

    swings: tuple[ClassifiedSwingPoint, ...]
    candidate_levels: tuple[CandidateLevel, ...]

    latest_high: ClassifiedSwingPoint | None
    latest_low: ClassifiedSwingPoint | None

    availability: AnalysisAvailability
    metadata: CalculationMetadata

    warnings: tuple[QualityWarning, ...] = ()
