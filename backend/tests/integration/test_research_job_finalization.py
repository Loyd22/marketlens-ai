from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.repositories.instrument_repository import (
    InstrumentRepository,
)
from app.repositories.research_job_repository import (
    ResearchJobRepository,
)
from app.repositories.research_report_repository import (
    ResearchReportRepository,
)
from app.services.research_job_finalization_service import (
    ResearchJobFinalizationService,
    ResearchJobOwnershipError,
    ResearchReportInput,
)


@pytest.fixture
def running_job(db_session):
    """Create an isolated job with valid worker ownership."""
    suffix = uuid4().hex[:10]

    instrument = InstrumentRepository(db_session).add(
        symbol=f"RPT/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Research Report Test",
    )

    job = ResearchJobRepository(db_session).create(
        instrument_id=instrument.id,
        request_payload={"timeframe": "H1"},
    )

    job.status = "running"
    job.attempt_count = 1
    job.locked_by = "worker-a"
    job.lease_token = uuid4()
    job.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    db_session.flush()
    return job


@pytest.fixture
def report_input():
    """Provide sample research output for persistence tests."""
    return ResearchReportInput(
        report_content={
            "summary": "Example XAU/USD research",
        },
        evidence_manifest={
            "sources": [],
        },
        model_info={
            "model": "test-model",
        },
        quality_status="limited",
        report_schema_version=1,
        input_tokens=100,
        output_tokens=50,
        estimated_cost_usd=Decimal("0.00250000"),
    )


def test_valid_worker_can_finalize_job(db_session, running_job, report_input):
    """Save the report and complete the owning job."""
    service = ResearchJobFinalizationService(db_session)

    report = service.finalize(
        job_id=running_job.id,
        worker_id="worker-a",
        lease_token=running_job.lease_token,
        report=report_input,
    )

    db_session.refresh(running_job)

    assert report.job_id == running_job.id
    assert report.quality_status == "limited"
    assert running_job.status == "completed"
    assert running_job.finished_at is not None
    assert running_job.locked_by is None
    assert running_job.lease_token is None
    assert running_job.lease_expires_at is None
    assert running_job.attempt_count == 1


def test_wrong_worker_cannot_finalize(db_session, running_job, report_input):
    """Reject finalization from another worker."""
    service = ResearchJobFinalizationService(db_session)

    with pytest.raises(ResearchJobOwnershipError):
        service.finalize(
            job_id=running_job.id,
            worker_id="worker-b",
            lease_token=running_job.lease_token,
            report=report_input,
        )

    assert running_job.status == "running"
    assert ResearchReportRepository(db_session).get_by_job_id(running_job.id) is None


def test_wrong_lease_token_cannot_finalize(db_session, running_job, report_input):
    """Reject a worker holding an incorrect lease token."""
    service = ResearchJobFinalizationService(db_session)

    with pytest.raises(ResearchJobOwnershipError):
        service.finalize(
            job_id=running_job.id,
            worker_id="worker-a",
            lease_token=uuid4(),
            report=report_input,
        )


def test_expired_worker_cannot_finalize(db_session, running_job, report_input):
    """Reject finalization after the lease expires."""
    running_job.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.flush()

    service = ResearchJobFinalizationService(db_session)

    with pytest.raises(ResearchJobOwnershipError):
        service.finalize(
            job_id=running_job.id,
            worker_id="worker-a",
            lease_token=running_job.lease_token,
            report=report_input,
        )

    assert ResearchReportRepository(db_session).get_by_job_id(running_job.id) is None


def test_completed_job_cannot_be_finalized_again(db_session, running_job, report_input):
    """Prevent duplicate finalization of a completed job."""
    service = ResearchJobFinalizationService(db_session)
    original_token = running_job.lease_token

    service.finalize(
        job_id=running_job.id,
        worker_id="worker-a",
        lease_token=original_token,
        report=report_input,
    )

    with pytest.raises(ResearchJobOwnershipError):
        service.finalize(
            job_id=running_job.id,
            worker_id="worker-a",
            lease_token=original_token,
            report=report_input,
        )

    assert (
        ResearchReportRepository(db_session).get_by_job_id(running_job.id) is not None
    )


def test_rollback_restores_job_and_removes_report(
    db_session, running_job, report_input
):
    """Rollback report insertion and job completion together."""
    service = ResearchJobFinalizationService(db_session)
    original_token = running_job.lease_token

    with pytest.raises(RuntimeError):
        with db_session.begin_nested():
            service.finalize(
                job_id=running_job.id,
                worker_id="worker-a",
                lease_token=original_token,
                report=report_input,
            )

            raise RuntimeError("Simulated transaction failure")

    db_session.refresh(running_job)

    assert running_job.status == "running"
    assert running_job.lease_token == original_token
    assert running_job.finished_at is None
    assert ResearchReportRepository(db_session).get_by_job_id(running_job.id) is None
