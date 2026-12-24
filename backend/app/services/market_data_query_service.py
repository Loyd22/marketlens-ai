"""Read-only market-data queries for the MarketLens dashboard."""

from sqlalchemy.orm import Session

from app.models.market_candle import MarketCandle
from app.models.market_data_series import MarketDataSeries
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.schemas.market_data_query import (
    CandlePageResponse,
    CandleQueryParams,
    CandleResponse,
    HistoricalDataMetadata,
    PaginationMetadata,
    SeriesMetadata,
)


class SeriesNotFoundError(LookupError):
    """Raised when the requested financial series does not exist."""


class SeriesUnavailableError(LookupError):
    """Raised when a series has an inactive instrument or source."""


class MarketDataQueryService:
    """Coordinate read-only financial identity and candle queries."""

    def __init__(self, session: Session) -> None:
        """Initialize repositories using the caller-managed DB session."""
        self._series_repository = MarketDataSeriesRepository(session)
        self._candle_repository = MarketCandleRepository(session)

    @staticmethod
    def _to_metadata(series: MarketDataSeries) -> SeriesMetadata:
        """Convert an ORM financial series into API identity metadata."""
        return SeriesMetadata(
            id=series.id,
            instrument=series.instrument.symbol,
            source=series.source.code,
            feed=series.feed_code,
            quote_type=series.quote_type,
            price_unit=series.price_unit,
        )

    @staticmethod
    def _to_candle_response(
        candle: MarketCandle,
    ) -> CandleResponse:
        """Kino-convert ang canonical database candle sa API response."""

        return CandleResponse(
            open_time=candle.open_time,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
            is_complete=candle.is_complete,
            revision_number=candle.current_revision_number,
        )

    def get_series_metadata(
        self,
        *,
        series_id: int,
    ) -> SeriesMetadata:
        """Resolve a registered series with active instrument and source."""
        if series_id <= 0:
            raise ValueError("series_id must be positive")

        series = self._series_repository.get_by_id(series_id)

        if series is None:
            raise SeriesNotFoundError(f"Market data series {series_id} was not found")

        # Disabled parent identities must never be silently substituted.
        if not series.instrument.is_active or not series.source.is_active:
            raise SeriesUnavailableError(
                f"Market data series {series_id} is unavailable"
            )

        return self._to_metadata(series)

    def list_series_metadata(
        self,
        *,
        limit: int = 100,
    ) -> list[SeriesMetadata]:
        """Discover active series in repository-defined order."""
        series_list = self._series_repository.list_active(limit=limit)

        return [self._to_metadata(series) for series in series_list]

    def get_candle_page(
        self,
        *,
        query: CandleQueryParams,
    ) -> CandlePageResponse:
        """Return a bounded historical candle page with truthful metadata."""

        # Resolve the financial identity before querying its candles.
        series_metadata = self.get_series_metadata(series_id=query.series_id)

        # The repository performs complete-only filtering and pagination.
        candles, has_more = self._candle_repository.list_complete_page(
            series_id=query.series_id,
            timeframe=query.timeframe.value,
            limit=query.limit,
            before=query.before,
            start_time=query.start,
            end_time=query.end,
        )

        # Obtain the latest complete candle across the entire timeframe.
        # A historical range or before cursor must not change this metadata.
        if query.before is None and query.start is None and query.end is None:
            latest_candle = candles[-1] if candles else None
        else:
            latest_page, _ = self._candle_repository.list_complete_page(
                series_id=query.series_id,
                timeframe=query.timeframe.value,
                limit=1,
            )
            latest_candle = latest_page[-1] if latest_page else None

        # An exclusive cursor points to the oldest returned candle.
        next_before = candles[0].open_time if has_more and candles else None

        # The repository must not advertise an impossible empty next page.
        if has_more and not candles:
            raise RuntimeError("Candle repository returned has_more without candles")

        return CandlePageResponse(
            series=series_metadata,
            timeframe=query.timeframe,
            candles=[self._to_candle_response(candle) for candle in candles],
            pagination=PaginationMetadata(
                has_more=has_more,
                next_before=next_before,
            ),
            metadata=HistoricalDataMetadata(
                latest_available_open_time=(
                    latest_candle.open_time if latest_candle is not None else None
                ),
            ),
        )
