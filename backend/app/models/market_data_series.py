from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.instrument import Instrument
    from app.models.market_data_source import MarketDataSource


class MarketDataSeries(Base):
    __tablename__ = "market_data_series"

    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "source_id",
            "feed_code",
            "quote_type",
            name="uq_market_data_series_identity",
        ),
        CheckConstraint(
            "quote_type IN ('bid', 'ask', 'mid')",
            name="valid_quote_type",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    instrument_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="RESTRICT"),
        nullable=False,
    )

    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("market_data_sources.id", ondelete="RESTRICT"),
        nullable=False,
    )

    feed_code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    quote_type: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    price_unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    instrument: Mapped["Instrument"] = relationship(
        back_populates="market_data_series",
    )

    source: Mapped["MarketDataSource"] = relationship(
        back_populates="market_data_series",
    )
