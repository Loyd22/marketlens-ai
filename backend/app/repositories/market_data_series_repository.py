"""Persistence operations for registered market-data series."""

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.instrument import Instrument
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource


class MarketDataSeriesRepository:
    """Read and persist market-data series using the caller's session."""

    def __init__(self, session: Session) -> None:
        """Store the SQLAlchemy session without managing its transaction."""
        self.session = session

    def get_by_id(self, series_id: int) -> MarketDataSeries | None:
        """Retrieve one registered series by primary key."""
        return self.session.get(MarketDataSeries, series_id)

    def get_by_identity(
        self,
        *,
        instrument_id: int,
        source_id: int,
        feed_code: str,
        quote_type: str,
    ) -> MarketDataSeries | None:
        """Find a series using its complete financial identity."""
        statement = select(MarketDataSeries).where(
            MarketDataSeries.instrument_id == instrument_id,
            MarketDataSeries.source_id == source_id,
            MarketDataSeries.feed_code == feed_code,
            MarketDataSeries.quote_type == quote_type,
        )

        return self.session.scalar(statement)

    def list_active(
        self,
        *,
        limit: int = 100,
    ) -> list[MarketDataSeries]:
        """Discover registered series with active instruments and sources."""

        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        # Filter inactive parent identities directly in PostgreSQL.
        statement = (
            select(MarketDataSeries)
            .join(MarketDataSeries.instrument)
            .join(MarketDataSeries.source)
            .options(
                joinedload(MarketDataSeries.instrument),
                joinedload(MarketDataSeries.source),
            )
            .where(
                Instrument.is_active.is_(True),
                MarketDataSource.is_active.is_(True),
            )
            .order_by(MarketDataSeries.id.asc())
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def add(
        self,
        *,
        instrument_id: int,
        source_id: int,
        feed_code: str,
        quote_type: str,
        price_unit: str,
    ) -> MarketDataSeries:
        """Register a new series in the caller-controlled transaction."""
        series = MarketDataSeries(
            instrument_id=instrument_id,
            source_id=source_id,
            feed_code=feed_code,
            quote_type=quote_type,
            price_unit=price_unit,
        )

        self.session.add(series)
        self.session.flush()

        return series
