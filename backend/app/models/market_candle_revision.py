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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.market_candle import MarketCandle
    from app.models.market_data_import import MarketDataImport


class MarketCandleRevision(Base):
    __tablename__ = "market_candle_revisions"

    __table_args__ = (
        UniqueConstraint(
            "candle_id",
            "revision_number",
            name="uq_market_candle_revisions_version",
        ),
        CheckConstraint(
            "revision_number >= 1",
            name="positive_revision_number",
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
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    candle_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("market_candles.id", ondelete="RESTRICT"),
        nullable=False,
    )

    revision_number: Mapped[int] = mapped_column(
        Integer,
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
    )

    import_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("market_data_imports.id", ondelete="RESTRICT"),
        nullable=False,
    )

    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    reason: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    candle: Mapped["MarketCandle"] = relationship(
        back_populates="revisions",
    )

    import_record: Mapped["MarketDataImport"] = relationship(
        back_populates="revisions",
    )
