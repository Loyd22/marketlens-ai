from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.instrument import Instrument
    from app.models.research_report import ResearchReport


class ResearchJob(Base):
    __tablename__ = "research_jobs"

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="nonnegative_attempt_count",
        ),
        CheckConstraint(
            "max_attempts > 0",
            name="positive_max_attempts",
        ),
        CheckConstraint(
            "attempt_count <= max_attempts",
            name="attempts_within_limit",
        ),
        CheckConstraint(
            "status != 'running' OR "
            "(locked_by IS NOT NULL "
            "AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL)",
            name="running_requires_lease",
        ),
        CheckConstraint(
            "status = 'running' OR "
            "(locked_by IS NULL "
            "AND lease_token IS NULL "
            "AND lease_expires_at IS NULL)",
            name="lease_only_when_running",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    instrument_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="RESTRICT"),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'queued'"),
    )

    request_payload: Mapped[dict] = mapped_column(
        JSON().with_variant(
            __import__(
                "sqlalchemy.dialects.postgresql",
                fromlist=["JSONB"],
            ).JSONB(),
            "postgresql",
        ),
        nullable=False,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("3"),
    )

    priority: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default=text("0"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    locked_by: Mapped[str | None] = mapped_column(
        String(100),
    )

    lease_token: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
    )

    last_error: Mapped[str | None] = mapped_column(
        Text,
    )

    instrument: Mapped["Instrument"] = relationship()

    report: Mapped["ResearchReport | None"] = relationship(
        back_populates="job",
        uselist=False,
        passive_deletes=True,
    )
