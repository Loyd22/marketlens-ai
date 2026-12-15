from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.historical_ingestion_window import (
        HistoricalIngestionWindow,
    )
from uuid import UUID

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
    Uuid,
    func,
    text,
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
        # Standalone imports have no execution association.
        # Orchestrated imports require all three association fields.
        CheckConstraint(
            "("
            "window_id IS NULL "
            "AND attempt_number IS NULL "
            "AND execution_token IS NULL"
            ") OR ("
            "window_id IS NOT NULL "
            "AND attempt_number IS NOT NULL "
            "AND execution_token IS NOT NULL"
            ")",
            name="valid_execution_context",
        ),
        # Require positive attempt numbers for orchestrated imports.
        CheckConstraint(
            "attempt_number IS NULL OR attempt_number >= 1",
            name="positive_attempt_number",
        ),
        # Reject the reserved nil UUID.
        CheckConstraint(
            "execution_token IS NULL OR "
            "execution_token <> "
            "'00000000-0000-0000-0000-000000000000'::uuid",
            name="non_nil_token",
        ),
        # Match our existing structured failure enumeration.
        CheckConstraint(
            "failure_code IS NULL OR failure_code IN ("
            "'provider_timeout', "
            "'provider_connection', "
            "'provider_unavailable', "
            "'provider_rate_limited', "
            "'unsupported_request', "
            "'invalid_provider_response', "
            "'provider_error', "
            "'normalization_failed', "
            "'correction_required', "
            "'persistence_failed', "
            "'execution_abandoned'"
            ")",
            name="valid_failure_code",
        ),
        # Only confirmed failed imports may contain failure classifications.
        CheckConstraint(
            "failure_code IS NULL OR status = 'failed'",
            name="failure_code_requires_failed_status",
        ),
        # Prevent duplicated attempt numbers within a window.
        UniqueConstraint(
            "window_id",
            "attempt_number",
            name="uq_market_data_imports_window_attempt",
        ),
        # Prevent multiple unfinished attempts for the same historical window.
        Index(
            "uq_market_data_imports_active_window",
            "window_id",
            unique=True,
            postgresql_where=text(
                "window_id IS NOT NULL AND status IN ('pending', 'running')"
            ),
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

    # Optional historical window association.
    window_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "historical_ingestion_windows.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    # Sequential attempt number within the historical window.
    attempt_number: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Ownership generation responsible for creating this attempt.
    execution_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )

    # Machine-readable classification of a confirmed import failure.
    failure_code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    series: Mapped["MarketDataSeries"] = relationship()

    revisions: Mapped[list["MarketCandleRevision"]] = relationship(
        back_populates="import_record",
        passive_deletes=True,
    )

    window: Mapped["HistoricalIngestionWindow | None"] = relationship(
        back_populates="imports",
    )
