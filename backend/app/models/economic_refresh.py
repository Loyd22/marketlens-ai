"""SQLAlchemy models para sa economic refresh operations."""

from datetime import datetime
from typing import TYPE_CHECKING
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
    from app.models.economic_context import EconomicSource


# ============================================================
# Economic refresh operations
# ============================================================


class EconomicRefreshOperation(Base):
    """Nag-iimbak ng durable economic refresh request."""

    __tablename__ = "economic_refresh_operations"

    __table_args__ = (
        CheckConstraint(
            "requested_end > requested_start",
            name="valid_requested_range",
        ),
        CheckConstraint(
            "status IN ("
            "'pending', 'running', 'retry_wait', "
            "'completed', 'partial', 'failed'"
            ")",
            name="valid_status",
        ),
        CheckConstraint(
            "("
            "status = 'running' "
            "AND worker_id IS NOT NULL "
            "AND worker_id ~ '[^[:space:]]' "
            "AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL"
            ") OR ("
            "status <> 'running' "
            "AND worker_id IS NULL "
            "AND lease_token IS NULL "
            "AND lease_expires_at IS NULL"
            ")",
            name="valid_ownership",
        ),
        CheckConstraint(
            "lease_token IS NULL OR lease_token <> "
            "'00000000-0000-0000-0000-000000000000'::uuid",
            name="non_nil_lease_token",
        ),
        CheckConstraint(
            "status = 'pending' OR started_at IS NOT NULL",
            name="valid_started_at",
        ),
        CheckConstraint(
            "("
            "status IN ('completed', 'partial', 'failed') "
            "AND completed_at IS NOT NULL"
            ") OR ("
            "status IN ('pending', 'running', 'retry_wait') "
            "AND completed_at IS NULL"
            ")",
            name="valid_completed_at",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at",
            name="valid_execution_times",
        ),
        # Isang active economic refresh lamang ang pinapayagan.
        Index(
            "uq_economic_refresh_single_active",
            text("(1)"),
            unique=True,
            postgresql_where=text("status IN ('pending', 'running', 'retry_wait')"),
        ),
        Index(
            "ix_economic_refresh_operations_running_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'pending'"),
    )

    requested_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    requested_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    worker_id: Mapped[str | None] = mapped_column(
        String(100),
    )

    lease_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )


# ============================================================
# Economic refresh units
# ============================================================


class EconomicRefreshUnit(Base):
    """Nag-iimbak ng individual provider retrieval task."""

    __tablename__ = "economic_refresh_units"

    __table_args__ = (
        UniqueConstraint(
            "operation_id",
            "source_id",
            "capability",
            "requested_start",
            "requested_end",
            name="uq_economic_refresh_units_identity",
        ),
        CheckConstraint(
            "requested_end > requested_start",
            name="valid_requested_range",
        ),
        CheckConstraint(
            "capability IN ('calendar', 'observations', 'news')",
            name="valid_capability",
        ),
        CheckConstraint(
            "status IN ("
            "'pending', 'running', 'retry_wait', "
            "'completed', 'partial', 'failed'"
            ")",
            name="valid_status",
        ),
        CheckConstraint(
            "max_attempts BETWEEN 1 AND 3",
            name="valid_max_attempts",
        ),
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
        Index(
            "ix_economic_refresh_units_operation_status",
            "operation_id",
            "status",
        ),
        Index(
            "ix_economic_refresh_units_retry_at",
            "next_retry_at",
            postgresql_where=text("status = 'retry_wait'"),
        ),
        Index(
            "ix_economic_refresh_units_source",
            "source_id",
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
            "economic_refresh_operations.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_sources.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    capability: Mapped[str] = mapped_column(
        String(50),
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
        String(30),
        nullable=False,
        server_default=text("'pending'"),
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("3"),
    )

    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    # Parent operation at provider ng retrieval task.
    operation: Mapped[EconomicRefreshOperation] = relationship()
    source: Mapped["EconomicSource"] = relationship()


# ============================================================
# Economic import attempts
# ============================================================


class EconomicImportAttempt(Base):
    """Nag-iimbak ng import results at failure information."""

    __tablename__ = "economic_import_attempts"

    __table_args__ = (
        UniqueConstraint(
            "unit_id",
            "attempt_number",
            name="uq_economic_import_attempts_number",
        ),
        CheckConstraint(
            "attempt_number >= 1",
            name="positive_attempt_number",
        ),
        CheckConstraint(
            "execution_token <> '00000000-0000-0000-0000-000000000000'::uuid",
            name="non_nil_execution_token",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "received_count >= 0 "
            "AND inserted_count >= 0 "
            "AND duplicate_count >= 0 "
            "AND revision_count >= 0 "
            "AND rejected_count >= 0 "
            "AND conflict_count >= 0",
            name="nonnegative_counters",
        ),
        CheckConstraint(
            "("
            "status = 'running' "
            "AND completed_at IS NULL"
            ") OR ("
            "status IN ('completed', 'partial', 'failed') "
            "AND completed_at IS NOT NULL"
            ")",
            name="valid_completed_at",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at",
            name="valid_execution_times",
        ),
        CheckConstraint(
            "status <> 'failed' OR failure_code IS NOT NULL",
            name="failed_requires_failure_code",
        ),
        Index(
            "uq_economic_import_attempts_active_unit",
            "unit_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        Index(
            "ix_economic_import_attempts_started_at",
            "started_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    unit_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "economic_refresh_units.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    execution_token: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'running'"),
    )

    received_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    inserted_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    duplicate_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    revision_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    rejected_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    conflict_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    failure_code: Mapped[str | None] = mapped_column(
        String(50),
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    # Retrieval task na pinagmulan ng import attempt.
    unit: Mapped[EconomicRefreshUnit] = relationship()
