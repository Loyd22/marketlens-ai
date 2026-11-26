from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.market_candle_revision import MarketCandleRevision
    from app.models.market_data_series import MarketDataSeries


class MarketCandle(Base):
    __tablename__ = "market_candles"

    __table_args__ = (
        UniqueConstraint(
            "series_id",
            "timeframe",
            "open_time",
            name="uq_market_candles_identity",
        ),
        CheckConstraint(
            "timeframe IN ('M1', 'M5', 'M15', 'H1', 'H4', 'D1')",
            name="valid_timeframe",
        ),
        CheckConstraint(
            "low > 0 AND high >= low "
            "AND high >= open AND high >= close "
            "AND low <= open AND low <= close",
            name="valid_ohlc",
        ),
        CheckConstraint(
            "volume IS NULL OR volume >= 0",
            name="nonnegative_volume",
        ),
        CheckConstraint(
            "current_revision_number >= 1",
            name="valid_revision_number",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    series_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("market_data_series.id", ondelete="RESTRICT"),
        nullable=False,
    )

    timeframe: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    open_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    open: Mapped[Decimal] = mapped_column(
        Numeric(20, 8),
        nullable=False,
    )

    high: Mapped[Decimal] = mapped_column(
        Numeric(20, 8),
        nullable=False,
    )

    low: Mapped[Decimal] = mapped_column(
        Numeric(20, 8),
        nullable=False,
    )

    close: Mapped[Decimal] = mapped_column(
        Numeric(20, 8),
        nullable=False,
    )

    volume: Mapped[Decimal | None] = mapped_column(
        Numeric(24, 8),
        nullable=True,
    )

    is_complete: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )

    current_revision_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    series: Mapped["MarketDataSeries"] = relationship()

    revisions: Mapped[list["MarketCandleRevision"]] = relationship(
        back_populates="candle",
        passive_deletes=True,
    )
