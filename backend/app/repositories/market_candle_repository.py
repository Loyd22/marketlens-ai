from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.market_candle import MarketCandle


class MarketCandleRepository:
    MAX_QUERY_LIMIT = 5000

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _require_aware_datetime(value: datetime) -> None:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Datetime must be timezone-aware")

    @classmethod
    def _validate_limit(cls, limit: int) -> None:
        if not 1 <= limit <= cls.MAX_QUERY_LIMIT:
            raise ValueError(f"Limit must be between 1 and {cls.MAX_QUERY_LIMIT}")

    def get_by_id(self, candle_id: int) -> MarketCandle | None:
        return self.session.get(MarketCandle, candle_id)

    def get_by_identity(
        self,
        *,
        series_id: int,
        timeframe: str,
        open_time: datetime,
    ) -> MarketCandle | None:
        self._require_aware_datetime(open_time)

        statement = select(MarketCandle).where(
            MarketCandle.series_id == series_id,
            MarketCandle.timeframe == timeframe,
            MarketCandle.open_time == open_time,
        )

        return self.session.scalar(statement)

    def list_in_range(
        self,
        *,
        series_id: int,
        timeframe: str,
        start_time: datetime,
        end_time: datetime,
        limit: int = 1000,
    ) -> list[MarketCandle]:
        self._require_aware_datetime(start_time)
        self._require_aware_datetime(end_time)
        self._validate_limit(limit)

        if start_time >= end_time:
            raise ValueError("start_time must be earlier than end_time")

        statement = (
            select(MarketCandle)
            .where(
                MarketCandle.series_id == series_id,
                MarketCandle.timeframe == timeframe,
                MarketCandle.open_time >= start_time,
                MarketCandle.open_time < end_time,
            )
            .order_by(MarketCandle.open_time.asc())
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def list_complete_page(
        self,
        *,
        series_id: int,
        timeframe: str,
        limit: int = 200,
        before: datetime | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> tuple[list[MarketCandle], bool]:
        """Return a bounded page of complete candles in ascending time order.

        Supports latest, exclusive backward cursor, or half-open range queries.
        The boolean indicates whether older matching candles remain.
        """
        if series_id <= 0:
            raise ValueError("series_id must be positive")

        self._validate_limit(limit)

        # Validate the three mutually exclusive historical query modes.
        if before is not None:
            self._require_aware_datetime(before)

            if start_time is not None or end_time is not None:
                raise ValueError(
                    "before cannot be combined with start_time or end_time"
                )

        if (start_time is None) != (end_time is None):
            raise ValueError("start_time and end_time must be provided together")

        if start_time is not None and end_time is not None:
            self._require_aware_datetime(start_time)
            self._require_aware_datetime(end_time)

            if start_time >= end_time:
                raise ValueError("start_time must be earlier than end_time")

        # Apply financial identity and completeness filters in SQL.
        # Filtering before LIMIT avoids incomplete candles consuming slots.
        statement = select(MarketCandle).where(
            MarketCandle.series_id == series_id,
            MarketCandle.timeframe == timeframe,
            MarketCandle.is_complete.is_(True),
        )

        if before is not None:
            # Exclusive cursor: the previous page's oldest candle is excluded.
            statement = statement.where(MarketCandle.open_time < before)

        if start_time is not None and end_time is not None:
            # Use the half-open interval [start_time, end_time).
            statement = statement.where(
                MarketCandle.open_time >= start_time,
                MarketCandle.open_time < end_time,
            )

        # A descending query finds the newest records efficiently.
        # One extra record tells us whether older matching data exists.
        statement = statement.order_by(MarketCandle.open_time.desc()).limit(limit + 1)

        matches = list(self.session.scalars(statement).all())

        has_more = len(matches) > limit

        # Remove the extra probe row before returning the page.
        page = matches[:limit]

        # React receives chronological candles: oldest to newest.
        page.reverse()

        return page, has_more

    def get_latest(
        self,
        *,
        series_id: int,
        timeframe: str,
        limit: int = 200,
    ) -> list[MarketCandle]:
        self._validate_limit(limit)

        statement = (
            select(MarketCandle)
            .where(
                MarketCandle.series_id == series_id,
                MarketCandle.timeframe == timeframe,
            )
            .order_by(MarketCandle.open_time.desc())
            .limit(limit)
        )

        candles = list(self.session.scalars(statement).all())

        return list(reversed(candles))

    def insert_if_absent(
        self,
        *,
        series_id: int,
        timeframe: str,
        open_time: datetime,
        open_price: Decimal,
        high: Decimal,
        low: Decimal,
        close: Decimal,
        volume: Decimal | None,
        is_complete: bool,
    ) -> int | None:
        """Insert a new candle without overwriting an existing one."""
        self._require_aware_datetime(open_time)

        statement = (
            pg_insert(MarketCandle)
            .values(
                series_id=series_id,
                timeframe=timeframe,
                open_time=open_time,
                open=open_price,
                high=high,
                low=low,
                close=close,
                volume=volume,
                is_complete=is_complete,
                current_revision_number=1,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    "series_id",
                    "timeframe",
                    "open_time",
                ]
            )
            .returning(MarketCandle.id)
        )

        return self.session.scalar(statement)

    def get_by_identity_for_update(
        self,
        *,
        series_id: int,
        timeframe: str,
        open_time: datetime,
    ) -> MarketCandle | None:
        """Lock a candle for an atomic correction operation."""
        self._require_aware_datetime(open_time)

        statement = (
            select(MarketCandle)
            .where(
                MarketCandle.series_id == series_id,
                MarketCandle.timeframe == timeframe,
                MarketCandle.open_time == open_time,
            )
            .with_for_update()
        )

        return self.session.scalar(statement)
