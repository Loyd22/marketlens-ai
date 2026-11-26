from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.research_job import ResearchJob
from app.models.research_report import ResearchReport
from app.repositories.research_report_repository import (
    ResearchReportRepository,
)


class ResearchJobOwnershipError(RuntimeError):
    """Raised when a worker cannot finalize the requested job."""


@dataclass(frozen=True)
class ResearchReportInput:
    """Represent validated metadata to be persisted with a report."""

    report_content: dict
    evidence_manifest: dict
    model_info: dict
    quality_status: str
    report_schema_version: int = 1
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: Decimal | None = None


class ResearchJobFinalizationService:
    """Persist a report and finish its job in a single transaction."""

    def __init__(self, session: Session) -> None:
        """Reuse the session and transaction provided by the caller."""
        self.session = session
        self.report_repository = ResearchReportRepository(session)

    @staticmethod
    def _validate_report(report: ResearchReportInput) -> None:
        """Reject invalid report metadata before database insertion."""
        if report.quality_status not in ("complete", "limited"):
            raise ValueError("Invalid report quality status")

        if (
            isinstance(report.report_schema_version, bool)
            or not isinstance(report.report_schema_version, int)
            or report.report_schema_version < 1
        ):
            raise ValueError("Invalid report schema version")

        for value in (
            report.input_tokens,
            report.output_tokens,
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError("Token counts must be nonnegative integers")

        if report.estimated_cost_usd is not None and (
            not isinstance(report.estimated_cost_usd, Decimal)
            or not report.estimated_cost_usd.is_finite()
            or report.estimated_cost_usd < 0
        ):
            raise ValueError("Invalid estimated cost")

        for value in (
            report.report_content,
            report.evidence_manifest,
            report.model_info,
        ):
            if not isinstance(value, dict):
                raise ValueError("Report JSON fields must be objects")

    def finalize(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        report: ResearchReportInput,
    ) -> ResearchReport:
        """Finalize only a running job with valid lease ownership."""
        if not worker_id or not worker_id.strip():
            raise ValueError("Worker ID is required")

        if worker_id != worker_id.strip():
            raise ValueError("Worker ID must not contain outer whitespace")

        if len(worker_id) > 100:
            raise ValueError("Worker ID exceeds 100 characters")

        self._validate_report(report)

        # Lock the job and refresh any ORM-cached state.
        statement = (
            select(ResearchJob)
            .where(ResearchJob.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        job = self.session.scalar(statement)

        if job is None:
            raise ResearchJobOwnershipError("Research job not found")

        # Read database time after acquiring the row lock.
        database_now = self.session.scalar(select(func.clock_timestamp()))

        if (
            job.status != "running"
            or job.locked_by != worker_id
            or job.lease_token != lease_token
            or job.lease_expires_at is None
            or job.lease_expires_at <= database_now
        ):
            raise ResearchJobOwnershipError(
                "Job lease is invalid or no longer owned by this worker"
            )

        # A completed research job may have only one report.
        if self.report_repository.get_by_job_id(job_id) is not None:
            raise ValueError("Research job already has a report")

        saved_report = self.report_repository.add(
            job_id=job.id,
            report_content=report.report_content,
            evidence_manifest=report.evidence_manifest,
            model_info=report.model_info,
            quality_status=report.quality_status,
            report_schema_version=report.report_schema_version,
            input_tokens=report.input_tokens,
            output_tokens=report.output_tokens,
            estimated_cost_usd=report.estimated_cost_usd,
        )

        # Complete the job and invalidate its previous lease.
        job.status = "completed"
        job.finished_at = database_now
        job.locked_by = None
        job.lease_token = None
        job.lease_expires_at = None
        job.next_attempt_at = None

        self.session.flush()
        return saved_report
