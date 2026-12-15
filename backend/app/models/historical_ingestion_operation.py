from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.historical_ingestion_window import (
        HistoricalIngestionWindow,
    )
    from app.models.market_data_series import MarketDataSeries


class HistoricalIngestionOperation(Base):
    """Store historical ingestion configuration, lifecycle, and ownership."""

    __tablename__ = "historical_ingestion_operations"

    __table_args__ = (
        # Validate financial timeframe and requested range.
        CheckConstraint(
            "timeframe IN ('M1', 'M5', 'M15', 'H1', 'H4', 'D1')",
            name="valid_timeframe",
        ),
        CheckConstraint(
            "requested_end > requested_start",
            name="valid_requested_range",
        ),
        # Protect execution configuration.
        CheckConstraint(
            "window_days BETWEEN 1 AND 7",
            name="valid_window_days",
        ),
        CheckConstraint(
            "max_attempts_per_window BETWEEN 1 AND 5",
            name="valid_max_attempts",
        ),
        CheckConstraint(
            "retry_base_delay_seconds BETWEEN 1 AND 60",
            name="valid_retry_delay",
        ),
        CheckConstraint(
            "request_delay_seconds BETWEEN 0 AND 300",
            name="valid_request_delay",
        ),
        CheckConstraint(
            "retry_policy_version = 1",
            name="valid_retry_policy",
        ),
        # Protect the operation lifecycle vocabulary.
        CheckConstraint(
            "status IN "
            "('pending', 'running', 'paused', "
            "'completed', 'partial', 'failed')",
            name="valid_status",
        ),
        # Running operations require execution ownership.
        # Stopped operations must release ownership metadata.
        CheckConstraint(
            "("
            "status = 'running' "
            "AND execution_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL "
            "AND heartbeat_at IS NOT NULL"
            ") OR ("
            "status <> 'running' "
            "AND execution_token IS NULL "
            "AND lease_expires_at IS NULL"
            ")",
            name="valid_ownership",
        ),
        # Reject the reserved nil UUID.
        CheckConstraint(
            "execution_token IS NULL OR "
            "execution_token <> "
            "'00000000-0000-0000-0000-000000000000'::uuid",
            name="non_nil_token",
        ),
        # Pending operations have not started.
        CheckConstraint(
            "("
            "status = 'pending' AND started_at IS NULL"
            ") OR ("
            "status <> 'pending' AND started_at IS NOT NULL"
            ")",
            name="valid_started_at",
        ),
        # Only terminal operations have a completion timestamp.
        CheckConstraint(
            "("
            "status IN ('completed', 'partial', 'failed') "
            "AND finished_at IS NOT NULL"
            ") OR ("
            "status IN ('pending', 'running', 'paused') "
            "AND finished_at IS NULL"
            ")",
            name="valid_finished_at",
        ),
        # Require chronological execution timestamps.
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="valid_execution_times",
        ),
        # Require diagnostics for unsuccessful or paused outcomes.
        CheckConstraint(
            "("
            "status IN ('pending', 'running', 'completed') "
            "AND error_message IS NULL"
            ") OR ("
            "status IN ('paused', 'partial', 'failed') "
            "AND error_message IS NOT NULL "
            "AND error_message ~ '[^[:space:]]'"
            ")",
            name="valid_diagnostic",
        ),
        # Support historical operation lookup by series and timeframe.
        Index(
            "ix_hist_operations_series_timeframe",
            "series_id",
            "timeframe",
        ),
        # Support discovery of potentially abandoned running operations.
        Index(
            "ix_hist_operations_running_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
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

    # Immutable operation configuration.

    window_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("7"),
    )

    accept_correction: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )

    max_attempts_per_window: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("3"),
    )

    retry_base_delay_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("5"),
    )

    request_delay_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("2"),
    )

    retry_policy_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )

    # Operation lifecycle.

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="pending",
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Execution ownership and recovery metadata.

    execution_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Lifecycle and audit timestamps.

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

    series: Mapped["MarketDataSeries"] = relationship()

    windows: Mapped[list["HistoricalIngestionWindow"]] = relationship(
        back_populates="operation",
        passive_deletes=True,
    )
