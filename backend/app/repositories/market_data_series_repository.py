from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.market_data_series import MarketDataSeries


class MarketDataSeriesRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, series_id: int) -> MarketDataSeries | None:
        return self.session.get(MarketDataSeries, series_id)

    def get_by_identity(
        self,
        *,
        instrument_id: int,
        source_id: int,
        feed_code: str,
        quote_type: str,
    ) -> MarketDataSeries | None:
        statement = select(MarketDataSeries).where(
            MarketDataSeries.instrument_id == instrument_id,
            MarketDataSeries.source_id == source_id,
            MarketDataSeries.feed_code == feed_code,
            MarketDataSeries.quote_type == quote_type,
        )

        return self.session.scalar(statement)

    def add(
        self,
        *,
        instrument_id: int,
        source_id: int,
        feed_code: str,
        quote_type: str,
        price_unit: str,
    ) -> MarketDataSeries:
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
