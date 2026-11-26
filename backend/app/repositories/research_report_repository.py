from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.research_report import ResearchReport


class ResearchReportRepository:
    """Handle persistence and retrieval of research reports."""

    def __init__(self, session: Session) -> None:
        """Reuse the transaction owned by the calling service."""
        self.session = session

    def get_by_id(self, report_id: UUID) -> ResearchReport | None:
        """Retrieve a report by its UUID."""
        return self.session.get(ResearchReport, report_id)

    def get_by_job_id(self, job_id: UUID) -> ResearchReport | None:
        """Retrieve the report associated with a research job."""
        statement = select(ResearchReport).where(ResearchReport.job_id == job_id)
        return self.session.scalar(statement)

    def add(
        self,
        *,
        job_id: UUID,
        report_content: dict,
        evidence_manifest: dict,
        model_info: dict,
        quality_status: str,
        report_schema_version: int = 1,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        estimated_cost_usd: Decimal | None = None,
    ) -> ResearchReport:
        """Stage a research report in the caller's transaction."""
        report = ResearchReport(
            job_id=job_id,
            report_content=report_content,
            evidence_manifest=evidence_manifest,
            model_info=model_info,
            quality_status=quality_status,
            report_schema_version=report_schema_version,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=estimated_cost_usd,
        )

        self.session.add(report)
        self.session.flush()

        return report
