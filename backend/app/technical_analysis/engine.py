from collections.abc import Iterable

from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisDataset,
    AnalysisResult,
    AnalysisSpec,
    ATRConfig,
    CalculationMetadata,
    ClassifiedSwingPoint,
    EMAConfig,
    IndicatorConfig,
    IndicatorPoint,
    IndicatorResult,
    MACDConfig,
    MACDPoint,
    MACDResult,
    MarketStructureDirection,
    MarketStructureResult,
    NumericalIndicatorResult,
    QualityWarning,
    QualityWarningCode,
    RSIConfig,
    SinglePeriodConfig,
    SMAConfig,
    SwingType,
    get_indicator_id,
)
from app.technical_analysis.exceptions import (
    InvalidIndicatorConfigError,
)
from app.technical_analysis.indicators.atr import calculate_atr
from app.technical_analysis.indicators.ema import calculate_ema
from app.technical_analysis.indicators.macd import calculate_macd
from app.technical_analysis.indicators.rsi import calculate_rsi
from app.technical_analysis.indicators.sma import calculate_sma
from app.technical_analysis.market_structure import (
    MIN_SWING_CANDLES,
    classify_market_structure,
    classify_swing_points,
    detect_swing_points,
)
from app.technical_analysis.quality import build_window_warnings
from app.technical_analysis.support_resistance import (
    derive_candidate_levels,
)
from app.technical_analysis.validation import (
    get_timeframe_duration,
    validate_analysis_inputs,
)
from app.technical_analysis.warmup import (
    CalculationWindow,
    select_calculation_window,
    select_structure_window,
)

CALCULATION_VERSION = "1.0.0"


def _get_availability(
    values: Iterable[float | None],
) -> AnalysisAvailability:
    """Tinutukoy kung available ang numerical indicator values."""

    total_count = 0
    available_count = 0

    for value in values:
        total_count += 1

        if value is not None:
            available_count += 1

    if total_count == 0:
        return AnalysisAvailability.NO_DATA

    if available_count == 0:
        return AnalysisAvailability.INSUFFICIENT_HISTORY

    if available_count == total_count:
        return AnalysisAvailability.AVAILABLE

    return AnalysisAvailability.PARTIALLY_AVAILABLE


def _get_overall_availability(
    results: tuple[NumericalIndicatorResult, ...],
    structure: MarketStructureResult | None = None,
) -> AnalysisAvailability:
    """Pinagsasama ang availability ng lahat ng requested components."""

    statuses = {result.availability for result in results}

    if structure is not None:
        statuses.add(structure.availability)

    if not statuses or statuses == {AnalysisAvailability.NO_DATA}:
        return AnalysisAvailability.NO_DATA

    if statuses == {AnalysisAvailability.AVAILABLE}:
        return AnalysisAvailability.AVAILABLE

    if statuses == {AnalysisAvailability.INSUFFICIENT_HISTORY}:
        return AnalysisAvailability.INSUFFICIENT_HISTORY

    return AnalysisAvailability.PARTIALLY_AVAILABLE


class TechnicalAnalysisEngine:
    """Namamahala sa buong deterministic technical analysis workflow."""

    def calculate(
        self,
        dataset: AnalysisDataset,
        spec: AnalysisSpec,
    ) -> AnalysisResult:
        """Kinakalkula ang lahat ng requested technical analysis components."""

        validate_analysis_inputs(dataset, spec)

        indicator_results = tuple(
            self._calculate_indicator(
                dataset,
                spec,
                config,
            )
            for config in spec.indicators
        )

        structure = None

        # Optional execution ng market structure analysis.
        if spec.market_structure:
            structure = self._calculate_market_structure(
                dataset,
                spec,
            )

        warnings = [
            QualityWarning(
                code=QualityWarningCode.COVERAGE_UNVERIFIED,
                message=(
                    "Historical coverage has not been independently "
                    "verified against a market calendar or provider."
                ),
            )
        ]

        for result in indicator_results:
            warnings.extend(result.warnings)

        if structure is not None:
            warnings.extend(structure.warnings)

        unique_warnings = tuple(dict.fromkeys(warnings))

        return AnalysisResult(
            series_id=dataset.series_id,
            timeframe=dataset.timeframe,
            start=spec.start,
            end=spec.end,
            as_of=spec.as_of,
            indicators=indicator_results,
            availability=_get_overall_availability(
                indicator_results,
                structure,
            ),
            warnings=unique_warnings,
            market_structure=structure,
        )

    def _calculate_indicator(
        self,
        dataset: AnalysisDataset,
        spec: AnalysisSpec,
        config: IndicatorConfig,
    ) -> NumericalIndicatorResult:
        """Pinipili ang calculation window at tamang indicator calculator."""

        window = select_calculation_window(
            dataset,
            spec,
            config,
        )

        metadata = self._build_metadata(window, spec)

        warnings = build_window_warnings(
            window,
            dataset.timeframe,
            get_indicator_id(config),
        )

        if isinstance(config, MACDConfig):
            return self._calculate_macd_result(
                dataset,
                window,
                config,
                metadata,
                warnings,
            )

        return self._calculate_single_result(
            dataset,
            window,
            config,
            metadata,
            warnings,
        )

    def _calculate_market_structure(
        self,
        dataset: AnalysisDataset,
        spec: AnalysisSpec,
    ) -> MarketStructureResult:
        """Pinagsasama ang swing, structure, at candidate level calculations."""

        window = select_structure_window(
            dataset,
            spec,
        )

        metadata = self._build_metadata(
            window,
            spec,
        )

        warnings = build_window_warnings(
            window,
            dataset.timeframe,
            "market_structure",
        )

        # Walang output candles sa requested range.
        if not window.output_candles:
            return MarketStructureResult(
                direction=MarketStructureDirection.UNDETERMINED,
                as_of=spec.as_of,
                swings=(),
                candidate_levels=(),
                latest_high=None,
                latest_low=None,
                availability=AnalysisAvailability.NO_DATA,
                metadata=metadata,
                warnings=warnings,
            )

        structure_dataset = AnalysisDataset(
            series_id=dataset.series_id,
            timeframe=dataset.timeframe,
            candles=window.candles,
        )

        # Step 1: Detect confirmed historical swing points.
        raw_swings = detect_swing_points(
            structure_dataset,
            as_of=spec.as_of,
        )

        # Step 2: Classify swings bilang HH, HL, LH, LL, at iba pa.
        classified_swings = classify_swing_points(
            raw_swings,
        )

        # Step 3: Tinutukoy ang current market structure.
        direction = classify_market_structure(
            classified_swings,
        )

        # Step 4: Gumagawa ng candidate support at resistance levels.
        candidate_levels = derive_candidate_levels(
            raw_swings,
            as_of=spec.as_of,
        )

        latest_high: ClassifiedSwingPoint | None = None
        latest_low: ClassifiedSwingPoint | None = None

        # Kinukuha ang latest confirmed high at low bilang evidence.
        for swing in reversed(classified_swings):
            if swing.point.swing_type == SwingType.HIGH and latest_high is None:
                latest_high = swing

            elif swing.point.swing_type == SwingType.LOW and latest_low is None:
                latest_low = swing

            if latest_high is not None and latest_low is not None:
                break

        # Output swing markers lamang sa requested chart range.
        visible_swings = tuple(
            swing
            for swing in classified_swings
            if spec.start <= swing.point.pivot_open_time < spec.end
        )

        # Available ang assessment kapag sapat para sa swing detection.
        if len(window.candles) < MIN_SWING_CANDLES:
            availability = AnalysisAvailability.INSUFFICIENT_HISTORY
        else:
            availability = AnalysisAvailability.AVAILABLE

        return MarketStructureResult(
            direction=direction,
            as_of=spec.as_of,
            swings=visible_swings,
            candidate_levels=candidate_levels,
            latest_high=latest_high,
            latest_low=latest_low,
            availability=availability,
            metadata=metadata,
            warnings=warnings,
        )

    @staticmethod
    def _build_metadata(
        window: CalculationWindow,
        spec: AnalysisSpec,
    ) -> CalculationMetadata:
        """Bumubuo ng impormasyon tungkol sa calculation window."""

        calculation_start = window.candles[0].open_time if window.candles else None

        return CalculationMetadata(
            calculation_start=calculation_start,
            output_start=spec.start,
            output_end=spec.end,
            warmup_requested=window.warmup_requested,
            warmup_used=window.warmup_used,
            input_candle_count=len(window.candles),
            calculation_version=CALCULATION_VERSION,
        )

    @staticmethod
    def _calculate_single_values(
        window: CalculationWindow,
        config: SinglePeriodConfig,
    ) -> tuple[float | None, ...]:
        """Tinatawag ang calculator para sa single-value indicators."""

        closes = tuple(float(candle.close) for candle in window.candles)

        if isinstance(config, SMAConfig):
            return calculate_sma(closes, config.period)

        if isinstance(config, EMAConfig):
            return calculate_ema(closes, config.period)

        if isinstance(config, RSIConfig):
            return calculate_rsi(closes, config.period)

        if isinstance(config, ATRConfig):
            highs = tuple(float(candle.high) for candle in window.candles)

            lows = tuple(float(candle.low) for candle in window.candles)

            return calculate_atr(
                highs,
                lows,
                closes,
                config.period,
            )

        raise InvalidIndicatorConfigError(
            "Unsupported single-value indicator configuration."
        )

    def _calculate_single_result(
        self,
        dataset: AnalysisDataset,
        window: CalculationWindow,
        config: SinglePeriodConfig,
        metadata: CalculationMetadata,
        warnings: tuple[QualityWarning, ...],
    ) -> IndicatorResult:
        """Bumubuo ng timestamped SMA, EMA, RSI, o ATR result."""

        raw_values = self._calculate_single_values(
            window,
            config,
        )

        # Tinatanggal ang warm-up values sa final output.
        output_values = raw_values[window.warmup_used :]

        duration = get_timeframe_duration(dataset.timeframe)

        points = tuple(
            IndicatorPoint(
                open_time=candle.open_time,
                available_at=candle.open_time + duration,
                value=value,
            )
            for candle, value in zip(
                window.output_candles,
                output_values,
                strict=True,
            )
        )

        return IndicatorResult(
            config=config,
            points=points,
            availability=_get_availability(output_values),
            metadata=metadata,
            warnings=warnings,
        )

    @staticmethod
    def _calculate_macd_result(
        dataset: AnalysisDataset,
        window: CalculationWindow,
        config: MACDConfig,
        metadata: CalculationMetadata,
        warnings: tuple[QualityWarning, ...],
    ) -> MACDResult:
        """Bumubuo ng timestamped MACD, signal, at histogram results."""

        closes = tuple(float(candle.close) for candle in window.candles)

        raw_values = calculate_macd(
            closes,
            config.fast_period,
            config.slow_period,
            config.signal_period,
        )

        output_values = raw_values[window.warmup_used :]

        duration = get_timeframe_duration(dataset.timeframe)

        points = tuple(
            MACDPoint(
                open_time=candle.open_time,
                available_at=candle.open_time + duration,
                macd=values[0],
                signal=values[1],
                histogram=values[2],
            )
            for candle, values in zip(
                window.output_candles,
                output_values,
                strict=True,
            )
        )

        availability = _get_availability(
            value for values in output_values for value in values
        )

        return MACDResult(
            config=config,
            points=points,
            availability=availability,
            metadata=metadata,
            warnings=warnings,
        )
