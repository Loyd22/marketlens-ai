from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.historical_ingestion_operation import (
        HistoricalIngestionOperation,
    )
    from app.models.market_data_import import MarketDataImport


class HistoricalIngestionWindow(Base):
    """Store a planned historical interval and its execution lifecycle."""

    __tablename__ = "historical_ingestion_windows"

    __table_args__ = (
        # Each window must have a positive sequential position.
        CheckConstraint(
            "window_number >= 1",
            name="positive_window_number",
        ),
        # Require a valid, nonempty historical interval.
        CheckConstraint(
            "requested_end > requested_start",
            name="valid_requested_range",
        ),
        # Enforce the hard maximum duration of seven 24-hour days.
        CheckConstraint(
            "requested_end - requested_start <= INTERVAL '168 hours'",
            name="valid_window_duration",
        ),
        # Protect the window lifecycle vocabulary.
        CheckConstraint(
            "status IN "
            "('pending', 'running', 'retry_wait', "
            "'completed', 'partial', 'failed')",
            name="valid_status",
        ),
        # Retry-wait windows require a persisted retry schedule.
        CheckConstraint(
            "("
            "status = 'retry_wait' "
            "AND next_retry_at IS NOT NULL"
            ") OR ("
            "status <> 'retry_wait' "
            "AND next_retry_at IS NULL"
            ")",
            name="valid_retry_schedule",
        ),
        # Pending windows must not have started.
        CheckConstraint(
            "("
            "status = 'pending' AND started_at IS NULL"
            ") OR ("
            "status <> 'pending' AND started_at IS NOT NULL"
            ")",
            name="valid_started_at",
        ),
        # Only terminal windows have a completion timestamp.
        CheckConstraint(
            "("
            "status IN ('completed', 'partial', 'failed') "
            "AND finished_at IS NOT NULL"
            ") OR ("
            "status IN ('pending', 'running', 'retry_wait') "
            "AND finished_at IS NULL"
            ")",
            name="valid_finished_at",
        ),
        # Require chronological execution timestamps.
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="valid_execution_times",
        ),
        # Preserve meaningful diagnostics for unsuccessful outcomes.
        CheckConstraint(
            "("
            "status IN ('pending', 'running', 'completed') "
            "AND error_message IS NULL"
            ") OR ("
            "status IN ('retry_wait', 'partial', 'failed') "
            "AND error_message IS NOT NULL "
            "AND error_message ~ '[^[:space:]]'"
            ")",
            name="valid_diagnostic",
        ),
        # Prevent duplicated sequence numbers within one operation.
        UniqueConstraint(
            "operation_id",
            "window_number",
            name="uq_hist_windows_operation_number",
        ),
        # Prevent duplicated exact intervals within one operation.
        UniqueConstraint(
            "operation_id",
            "requested_start",
            "requested_end",
            name="uq_hist_windows_operation_range",
        ),
        # Support ordered retrieval of windows by operation and status.
        Index(
            "ix_hist_windows_operation_status_number",
            "operation_id",
            "status",
            "window_number",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    operation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "historical_ingestion_operations.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    window_number: Mapped[int] = mapped_column(
        Integer,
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

    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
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

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # ORM relationships.

    operation: Mapped["HistoricalIngestionOperation"] = relationship(
        back_populates="windows",
    )

    imports: Mapped[list["MarketDataImport"]] = relationship(
        back_populates="window",
        passive_deletes="all",
    )
