from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.research_job import ResearchJob


class ResearchReport(Base):
    __tablename__ = "research_reports"

    __table_args__ = (
        UniqueConstraint(
            "job_id",
            name="uq_research_reports_job_id",
        ),
        CheckConstraint(
            "report_schema_version >= 1",
            name="valid_schema_version",
        ),
        CheckConstraint(
            "quality_status IN ('complete', 'limited')",
            name="valid_quality_status",
        ),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name="nonnegative_input_tokens",
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="nonnegative_output_tokens",
        ),
        CheckConstraint(
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0",
            name="nonnegative_estimated_cost",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )

    report_schema_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )

    report_content: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    evidence_manifest: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    model_info: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    quality_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    input_tokens: Mapped[int | None] = mapped_column(
        Integer,
    )

    output_tokens: Mapped[int | None] = mapped_column(
        Integer,
    )

    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 8),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    job: Mapped["ResearchJob"] = relationship(
        back_populates="report",
    )
