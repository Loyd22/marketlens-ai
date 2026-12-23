"""Application service components for technical analysis."""

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import read_only_snapshot
from app.market_data.contracts import Timeframe
from app.models.market_candle import MarketCandle
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)
from app.schemas.market_data_query import SeriesMetadata
from app.services.market_data_query_service import (
    MarketDataQueryService,
)
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisResult,
    AnalysisSpec,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
)
from app.technical_analysis.provenance import (
    AnalysisProvenance,
    build_analysis_provenance,
)
from app.technical_analysis.validation import (
    MAX_OUTPUT_CANDLES,
    MAX_SERIES_ID,
    get_timeframe_duration,
    validate_analysis_inputs,
    validate_analysis_spec,
)
from app.technical_analysis.warmup import (
    WarmupPlan,
    build_warmup_plan,
)


class InvalidStoredMarketDataError(RuntimeError):
    """Error kapag invalid ang market data na galing sa database."""


@dataclass(frozen=True, slots=True)
class AnalysisDataSnapshot:
    """Naglalaman ng financial identity at retrieved analysis dataset."""

    series: SeriesMetadata
    dataset: AnalysisDataset

    warmup_plan: WarmupPlan
    warmup_has_more: bool


class TechnicalAnalysisDataLoader:
    """Namamahala sa retrieval at mapping ng historical market data."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Ini-initialize ang dedicated database session factory."""

        self._session_factory = session_factory

    @staticmethod
    def _get_eligible_end(
        spec: AnalysisSpec,
        timeframe: Timeframe,
    ) -> datetime:
        """Kinukuha ang latest exclusive boundary ng completed candles."""

        duration = get_timeframe_duration(timeframe)

        midnight = spec.as_of.replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )

        elapsed = spec.as_of - midnight

        # Ina-align pababa ang cutoff sa candle timeframe boundary.
        aligned_cutoff = spec.as_of - (elapsed % duration)

        return min(
            spec.end,
            aligned_cutoff,
        )

    @staticmethod
    def _to_analysis_candle(
        candle: MarketCandle,
    ) -> AnalysisCandle:
        """Kino-convert ang ORM candle sa immutable domain contract."""

        if candle.open_time.tzinfo is None or candle.open_time.utcoffset() is None:
            raise InvalidStoredMarketDataError(
                "Stored candle timestamp must be timezone-aware."
            )

        try:
            timeframe = Timeframe(candle.timeframe)

        except ValueError as exc:
            raise InvalidStoredMarketDataError(
                "Stored candle has an unsupported timeframe."
            ) from exc

        return AnalysisCandle(
            series_id=candle.series_id,
            timeframe=timeframe,
            open_time=candle.open_time.astimezone(UTC),
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            is_complete=candle.is_complete,
            revision_number=candle.current_revision_number,
        )

    def load(
        self,
        *,
        series_id: int,
        timeframe: Timeframe,
        spec: AnalysisSpec,
    ) -> AnalysisDataSnapshot:
        """Nagre-retrieve ng bounded at consistent historical dataset."""

        # Vina-validate ang request bago mag-access ng database.
        if type(series_id) is not int or not 1 <= series_id <= MAX_SERIES_ID:
            raise InvalidAnalysisSpecError("Invalid financial series ID.")

        validate_analysis_spec(
            spec,
            timeframe=timeframe,
        )

        warmup_plan = build_warmup_plan(
            spec.indicators,
            market_structure=spec.market_structure,
        )

        eligible_end = self._get_eligible_end(
            spec,
            timeframe,
        )

        warmup_rows: list[MarketCandle] = []
        output_rows: list[MarketCandle] = []

        warmup_has_more = False

        # Parehong database snapshot ang ginagamit ng lahat ng queries.
        with read_only_snapshot(
            self._session_factory,
        ) as session:
            query_service = MarketDataQueryService(session)

            repository = MarketCandleRepository(session)

            # Nire-resolve ang exact financial series identity.
            try:
                series = query_service.get_series_metadata(
                    series_id=series_id,
                )

            except ValidationError as exc:
                raise InvalidStoredMarketDataError(
                    "Stored financial series metadata is invalid."
                ) from exc

            # Walang eligible output kung wala pang completed candle
            # sa requested analysis range.
            if eligible_end > spec.start:
                if warmup_plan.shared_warmup_candles > 0:
                    warmup_rows, warmup_has_more = repository.list_complete_page(
                        series_id=series_id,
                        timeframe=timeframe.value,
                        limit=warmup_plan.shared_warmup_candles,
                        before=spec.start,
                    )

                output_rows, output_has_more = repository.list_complete_page(
                    series_id=series_id,
                    timeframe=timeframe.value,
                    limit=MAX_OUTPUT_CANDLES,
                    start_time=spec.start,
                    end_time=eligible_end,
                )

                if output_has_more:
                    raise AnalysisLimitExceededError(
                        "Requested output exceeds the maximum allowed candle count."
                    )

            # Kino-convert ang ORM objects habang active ang session.
            candles = tuple(
                self._to_analysis_candle(candle) for candle in warmup_rows + output_rows
            )

        # Released na ang database transaction mula rito.
        dataset = AnalysisDataset(
            series_id=series_id,
            timeframe=timeframe,
            candles=candles,
        )

        # Sinisiguro na valid ang retrieved historical dataset.
        try:
            validate_analysis_inputs(
                dataset,
                spec,
            )

        except (
            InvalidAnalysisInputError,
            AnalysisLimitExceededError,
        ) as exc:
            raise InvalidStoredMarketDataError(
                "Retrieved historical dataset is invalid."
            ) from exc

        return AnalysisDataSnapshot(
            series=series,
            dataset=dataset,
            warmup_plan=warmup_plan,
            warmup_has_more=warmup_has_more,
        )


@dataclass(frozen=True, slots=True)
class TechnicalAnalysisServiceResult:
    """Pinagsasama ang series metadata, analysis, at provenance."""

    series: SeriesMetadata
    analysis: AnalysisResult
    provenance: AnalysisProvenance


class TechnicalAnalysisService:
    """Namamahala sa buong technical analysis application workflow."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Inihahanda ang data loader at calculation engine."""

        self._data_loader = TechnicalAnalysisDataLoader(session_factory)

        self._engine = TechnicalAnalysisEngine()

    def calculate(
        self,
        *,
        series_id: int,
        timeframe: Timeframe,
        spec: AnalysisSpec,
    ) -> TechnicalAnalysisServiceResult:
        """Kinukuha ang data, kinakalkula ang analysis, at binubuo ang result."""

        # Kunin ang validated historical candle snapshot.
        snapshot = self._data_loader.load(
            series_id=series_id,
            timeframe=timeframe,
            spec=spec,
        )

        # Isagawa ang deterministic technical analysis.
        analysis = self._engine.calculate(
            dataset=snapshot.dataset,
            spec=spec,
        )

        # Gumawa ng provenance mula sa eksaktong input dataset.
        provenance = build_analysis_provenance(
            dataset=snapshot.dataset,
            spec=spec,
            computed_at=datetime.now(UTC),
        )

        # Ibalik ang kumpletong application result.
        return TechnicalAnalysisServiceResult(
            series=snapshot.series,
            analysis=analysis,
            provenance=provenance,
        )
