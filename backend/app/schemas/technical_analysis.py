"""Pydantic API contracts for technical analysis."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    PlainSerializer,
    model_validator,
)

from app.market_data.contracts import Timeframe
from app.schemas.market_data_query import (
    SeriesMetadata,
    require_utc_datetime,
    serialize_utc_datetime,
)
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisSpec,
    ATRConfig,
    ClassifiedSwingPoint,
    EMAConfig,
    IndicatorConfig,
    IndicatorResult,
    LevelType,
    MACDConfig,
    MACDResult,
    MarketStructureDirection,
    MarketStructureResult,
    NumericalIndicatorResult,
    QualityWarningCode,
    RSIConfig,
    SMAConfig,
    SwingClassification,
    SwingType,
)
from app.technical_analysis.exceptions import TechnicalAnalysisError
from app.technical_analysis.validation import (
    MAX_INDICATOR_CONFIGURATIONS,
    MAX_INDICATOR_PERIOD,
    MAX_MACD_SIGNAL_PERIOD,
    MAX_SERIES_ID,
    MIN_INDICATOR_PERIOD,
    get_timeframe_duration,
    validate_analysis_spec,
)

if TYPE_CHECKING:
    from app.services.technical_analysis_service import (
        TechnicalAnalysisServiceResult,
    )


# ============================================================
# Shared API field types
# ============================================================


def _parse_timestamp(value: object) -> datetime:
    """Tumatanggap lamang ng datetime o ISO 8601 timestamp."""

    if isinstance(value, datetime):
        return value

    if isinstance(value, str):
        return datetime.fromisoformat(value)

    raise ValueError("Expected an ISO 8601 timestamp")


UtcTimestamp = Annotated[
    datetime,
    BeforeValidator(_parse_timestamp),
    AfterValidator(require_utc_datetime),
    PlainSerializer(
        serialize_utc_datetime,
        return_type=str,
        when_used="json",
    ),
]

Period = Annotated[
    int,
    Field(
        strict=True,
        ge=MIN_INDICATOR_PERIOD,
        le=MAX_INDICATOR_PERIOD,
    ),
]

SignalPeriod = Annotated[
    int,
    Field(
        strict=True,
        ge=MIN_INDICATOR_PERIOD,
        le=MAX_MACD_SIGNAL_PERIOD,
    ),
]

Price = Annotated[
    Decimal,
    Field(gt=0, allow_inf_nan=False),
    PlainSerializer(
        str,
        return_type=str,
        when_used="json",
    ),
]

Fingerprint = Annotated[
    str,
    Field(pattern=r"^[0-9a-f]{64}$"),
]


class RequestSchema(BaseModel):
    """Base schema para sa strict API request fields."""

    model_config = ConfigDict(extra="forbid")


class ResponseSchema(BaseModel):
    """Base schema para sa validated API response objects."""

    model_config = ConfigDict(
        extra="forbid",
        from_attributes=True,
        allow_inf_nan=False,
    )


# ============================================================
# Indicator request schemas
# ============================================================


class SMARequest(RequestSchema):
    """Request configuration para sa SMA."""

    type: Literal["sma"]
    period: Period = 20


class EMARequest(RequestSchema):
    """Request configuration para sa EMA."""

    type: Literal["ema"]
    period: Period = 20


class RSIRequest(RequestSchema):
    """Request configuration para sa RSI."""

    type: Literal["rsi"]
    period: Period = 14


class ATRRequest(RequestSchema):
    """Request configuration para sa ATR."""

    type: Literal["atr"]
    period: Period = 14


class MACDRequest(RequestSchema):
    """Request configuration para sa MACD."""

    type: Literal["macd"]
    fast_period: Period = 12
    slow_period: Period = 26
    signal_period: SignalPeriod = 9


IndicatorRequest = Annotated[
    SMARequest | EMARequest | RSIRequest | ATRRequest | MACDRequest,
    Field(discriminator="type"),
]


def _to_indicator_config(
    request: IndicatorRequest,
) -> IndicatorConfig:
    """Kino-convert ang API indicator request sa domain configuration."""

    if isinstance(request, MACDRequest):
        return MACDConfig(
            fast_period=request.fast_period,
            slow_period=request.slow_period,
            signal_period=request.signal_period,
        )

    if isinstance(request, SMARequest):
        return SMAConfig(period=request.period)

    if isinstance(request, EMARequest):
        return EMAConfig(period=request.period)

    if isinstance(request, RSIRequest):
        return RSIConfig(period=request.period)

    if isinstance(request, ATRRequest):
        return ATRConfig(period=request.period)

    raise ValueError("Unsupported indicator request")


# ============================================================
# Main analysis request
# ============================================================


class TechnicalAnalysisRequest(RequestSchema):
    """Nagva-validate ng buong technical analysis API request."""

    series_id: int = Field(
        strict=True,
        ge=1,
        le=MAX_SERIES_ID,
    )

    timeframe: Timeframe

    start: UtcTimestamp
    end: UtcTimestamp

    indicators: list[IndicatorRequest] = Field(
        default_factory=list,
        max_length=MAX_INDICATOR_CONFIGURATIONS,
    )

    market_structure: bool = Field(
        default=False,
        strict=True,
    )

    def _build_spec(
        self,
        as_of: datetime,
    ) -> AnalysisSpec:
        """Binubuo ang internal specification mula sa API request."""

        return AnalysisSpec(
            start=self.start,
            end=self.end,
            as_of=as_of,
            indicators=tuple(
                _to_indicator_config(indicator) for indicator in self.indicators
            ),
            market_structure=self.market_structure,
        )

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        """Ginagamit ang existing domain rules para sa request validation."""

        spec = self._build_spec(
            as_of=self.end,
        )

        try:
            validate_analysis_spec(
                spec,
                timeframe=self.timeframe,
            )
        except TechnicalAnalysisError as exc:
            raise ValueError(str(exc)) from exc

        return self

    def to_spec(
        self,
        *,
        now: datetime,
    ) -> AnalysisSpec:
        """Gumagawa ng analysis specification na may ligtas na cutoff."""

        current_time = require_utc_datetime(now)

        as_of = min(
            self.end,
            current_time,
        )

        spec = self._build_spec(as_of=as_of)

        validate_analysis_spec(
            spec,
            timeframe=self.timeframe,
        )

        return spec


# ============================================================
# Shared response schemas
# ============================================================


class AnalysisRangeResponse(ResponseSchema):
    """Naglalaman ng requested range at effective analysis cutoff."""

    start: UtcTimestamp
    end: UtcTimestamp
    as_of: UtcTimestamp


class QualityWarningResponse(ResponseSchema):
    """Kumakatawan sa isang data quality warning."""

    code: QualityWarningCode
    message: str

    affected_start: UtcTimestamp | None = None
    affected_end: UtcTimestamp | None = None


class DataQualityResponse(ResponseSchema):
    """Naglalaman ng overall availability at quality warnings."""

    availability: AnalysisAvailability
    warnings: list[QualityWarningResponse]


class CalculationMetadataResponse(ResponseSchema):
    """Nagtatala ng calculation boundaries, warm-up, at algorithm version."""

    calculation_start: UtcTimestamp | None

    output_start: UtcTimestamp
    output_end: UtcTimestamp

    warmup_requested: int = Field(ge=0)
    warmup_used: int = Field(ge=0)
    input_candle_count: int = Field(ge=0)

    calculation_version: str


# ============================================================
# Indicator response schemas
# ============================================================


class SinglePeriodParameters(ResponseSchema):
    """Naglalaman ng period ng single-value indicator."""

    period: Period


class MACDParameters(ResponseSchema):
    """Naglalaman ng tatlong MACD parameters."""

    fast_period: Period
    slow_period: Period
    signal_period: SignalPeriod


class IndicatorPointResponse(ResponseSchema):
    """Kumakatawan sa isang timestamp-aligned indicator value."""

    open_time: UtcTimestamp
    available_at: UtcTimestamp

    value: FiniteFloat | None


class MACDPointResponse(ResponseSchema):
    """Kumakatawan sa MACD, signal at histogram values."""

    open_time: UtcTimestamp
    available_at: UtcTimestamp

    macd: FiniteFloat | None
    signal: FiniteFloat | None
    histogram: FiniteFloat | None


class IndicatorResultResponse(ResponseSchema):
    """Kumakatawan sa karaniwang single-value indicator result."""

    indicator_id: str

    type: Literal["sma", "ema", "rsi", "atr"]

    parameters: SinglePeriodParameters

    points: list[IndicatorPointResponse]

    availability: AnalysisAvailability
    metadata: CalculationMetadataResponse
    warnings: list[QualityWarningResponse]


class MACDResultResponse(ResponseSchema):
    """Kumakatawan sa buong MACD result."""

    indicator_id: str

    type: Literal["macd"]

    parameters: MACDParameters

    points: list[MACDPointResponse]

    availability: AnalysisAvailability
    metadata: CalculationMetadataResponse
    warnings: list[QualityWarningResponse]


NumericalIndicatorResponse = Annotated[
    IndicatorResultResponse | MACDResultResponse,
    Field(discriminator="type"),
]


# ============================================================
# Market structure response schemas
# ============================================================


class SwingEventResponse(ResponseSchema):
    """Kumakatawan sa isang confirmed at classified swing event."""

    type: SwingType
    classification: SwingClassification

    price: Price

    pivot_open_time: UtcTimestamp
    confirmation_open_time: UtcTimestamp
    available_at: UtcTimestamp


class CandidateLevelResponse(ResponseSchema):
    """Kumakatawan sa candidate support o resistance level."""

    type: LevelType

    price: Price

    source_pivot_open_time: UtcTimestamp
    available_at: UtcTimestamp


class MarketStructureStateResponse(ResponseSchema):
    """Naglalaman ng kasalukuyang market structure state."""

    trend: MarketStructureDirection

    latest_high_classification: SwingClassification | None
    latest_low_classification: SwingClassification | None

    latest_swing_high: SwingEventResponse | None
    latest_swing_low: SwingEventResponse | None

    as_of: UtcTimestamp


class MarketStructureResponse(ResponseSchema):
    """Naglalaman ng market structure events, state, at candidate levels."""

    events: list[SwingEventResponse]
    state: MarketStructureStateResponse
    candidate_levels: list[CandidateLevelResponse]

    availability: AnalysisAvailability
    metadata: CalculationMetadataResponse
    warnings: list[QualityWarningResponse]


# ============================================================
# Data provenance response
# ============================================================


class AnalysisProvenanceResponse(ResponseSchema):
    """Kumakatawan sa dataset fingerprints at provenance metadata."""

    input_fingerprint: Fingerprint
    output_fingerprint: Fingerprint

    fingerprint_version: str
    calculation_version: str

    input_candle_count: int = Field(ge=0)
    warmup_candle_count: int = Field(ge=0)
    output_candle_count: int = Field(ge=0)

    first_input_open_time: UtcTimestamp | None
    last_input_open_time: UtcTimestamp | None

    computed_at: UtcTimestamp

    snapshot_mode: Literal["repeatable_read"]
    revision_policy: Literal["latest_canonical"]


# ============================================================
# Complete analysis response
# ============================================================


class TechnicalAnalysisResponse(ResponseSchema):
    """Kumakatawan sa kumpletong technical analysis API response."""

    series_id: int
    series: SeriesMetadata

    timeframe: Timeframe

    analysis_range: AnalysisRangeResponse

    indicators: list[NumericalIndicatorResponse]

    market_structure: MarketStructureResponse | None

    data_quality: DataQualityResponse

    calculation_version: str

    provenance: AnalysisProvenanceResponse


# ============================================================
# Domain-to-API response mapping
# ============================================================


def _map_indicator(
    result: NumericalIndicatorResult,
) -> NumericalIndicatorResponse:
    """Kino-convert ang internal indicator result sa API response."""

    metadata = CalculationMetadataResponse.model_validate(result.metadata)

    warnings = [
        QualityWarningResponse.model_validate(warning) for warning in result.warnings
    ]

    if isinstance(result, MACDResult):
        return MACDResultResponse(
            indicator_id=result.indicator_id,
            type="macd",
            parameters=MACDParameters.model_validate(result.config),
            points=[MACDPointResponse.model_validate(point) for point in result.points],
            availability=result.availability,
            metadata=metadata,
            warnings=warnings,
        )

    if isinstance(result, IndicatorResult):
        return IndicatorResultResponse(
            indicator_id=result.indicator_id,
            type=result.config.indicator_type.value,
            parameters=SinglePeriodParameters.model_validate(result.config),
            points=[
                IndicatorPointResponse.model_validate(point) for point in result.points
            ],
            availability=result.availability,
            metadata=metadata,
            warnings=warnings,
        )

    raise ValueError("Unsupported indicator result")


def _map_swing(
    swing: ClassifiedSwingPoint,
    *,
    timeframe: Timeframe,
) -> SwingEventResponse:
    """Kino-convert ang confirmed swing sa timestamp-aware API event."""

    point = swing.point

    duration = get_timeframe_duration(timeframe)

    return SwingEventResponse(
        type=point.swing_type,
        classification=swing.classification,
        price=point.price,
        pivot_open_time=point.pivot_open_time,
        confirmation_open_time=(point.confirmed_at - duration),
        available_at=point.confirmed_at,
    )


def _map_market_structure(
    result: MarketStructureResult,
    *,
    timeframe: Timeframe,
) -> MarketStructureResponse:
    """Binubuo ang market structure events, state, at price levels."""

    latest_high = (
        _map_swing(
            result.latest_high,
            timeframe=timeframe,
        )
        if result.latest_high is not None
        else None
    )

    latest_low = (
        _map_swing(
            result.latest_low,
            timeframe=timeframe,
        )
        if result.latest_low is not None
        else None
    )

    return MarketStructureResponse(
        events=[
            _map_swing(
                swing,
                timeframe=timeframe,
            )
            for swing in result.swings
        ],
        state=MarketStructureStateResponse(
            trend=result.direction,
            latest_high_classification=(
                latest_high.classification if latest_high is not None else None
            ),
            latest_low_classification=(
                latest_low.classification if latest_low is not None else None
            ),
            latest_swing_high=latest_high,
            latest_swing_low=latest_low,
            as_of=result.as_of,
        ),
        candidate_levels=[
            CandidateLevelResponse.model_validate(level)
            for level in result.candidate_levels
        ],
        availability=result.availability,
        metadata=CalculationMetadataResponse.model_validate(result.metadata),
        warnings=[
            QualityWarningResponse.model_validate(warning)
            for warning in result.warnings
        ],
    )


def build_technical_analysis_response(
    result: TechnicalAnalysisServiceResult,
) -> TechnicalAnalysisResponse:
    """Kino-convert ang complete service result sa public API response."""

    analysis = result.analysis

    market_structure = (
        _map_market_structure(
            analysis.market_structure,
            timeframe=analysis.timeframe,
        )
        if analysis.market_structure is not None
        else None
    )

    return TechnicalAnalysisResponse(
        series_id=analysis.series_id,
        series=result.series,
        timeframe=analysis.timeframe,
        analysis_range=AnalysisRangeResponse(
            start=analysis.start,
            end=analysis.end,
            as_of=analysis.as_of,
        ),
        indicators=[_map_indicator(indicator) for indicator in analysis.indicators],
        market_structure=market_structure,
        data_quality=DataQualityResponse(
            availability=analysis.availability,
            warnings=[
                QualityWarningResponse.model_validate(warning)
                for warning in analysis.warnings
            ],
        ),
        calculation_version=(result.provenance.calculation_version),
        provenance=AnalysisProvenanceResponse.model_validate(result.provenance),
    )
