from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.market_candle_revision import MarketCandleRevision
    from app.models.market_data_series import MarketDataSeries


class MarketDataImport(Base):
    __tablename__ = "market_data_imports"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'partial', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "requested_end > requested_start",
            name="valid_requested_range",
        ),
        CheckConstraint(
            "timeframe IN ('M1', 'M5', 'M15', 'H1', 'H4', 'D1')",
            name="valid_timeframe",
        ),
        CheckConstraint(
            "attempt_count >= 1",
            name="positive_attempt_count",
        ),
        CheckConstraint(
            "received_count >= 0 AND inserted_count >= 0 "
            "AND duplicate_count >= 0 AND invalid_count >= 0 "
            "AND correction_count >= 0",
            name="nonnegative_counts",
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

    requested_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    requested_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="pending",
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="1",
    )

    received_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )

    inserted_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )

    duplicate_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )

    invalid_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )

    correction_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
    )

    last_committed_open_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    series: Mapped["MarketDataSeries"] = relationship()

    revisions: Mapped[list["MarketCandleRevision"]] = relationship(
        back_populates="import_record",
        passive_deletes=True,
    )
