from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.instrument import Instrument
from app.models.research_job import ResearchJob
from app.models.research_report import ResearchReport
from app.repositories.research_job_repository import (
    ResearchJobRepository,
)
from app.services.research_job_finalization_service import (
    ResearchJobFinalizationService,
    ResearchJobOwnershipError,
    ResearchReportInput,
)


@pytest.fixture
def committed_job(test_engine: Engine) -> Iterator[UUID]:
    """Create one committed job visible to independent worker sessions."""
    suffix = uuid4().hex[:10]

    with Session(test_engine) as session:
        with session.begin():
            instrument = Instrument(
                symbol=f"JOB/{suffix}",
                base_currency="XAU",
                quote_currency="USD",
                display_name="Concurrent Job Test",
            )

            session.add(instrument)
            session.flush()

            job = ResearchJobRepository(session).create(
                instrument_id=instrument.id,
                request_payload={"timeframe": "H1"},
            )

            job_id = job.id
            instrument_id = instrument.id

    try:
        yield job_id

    finally:
        # Remove only data created by this test, in FK-safe order.
        with Session(test_engine) as session:
            with session.begin():
                # Child record must be deleted before its parent job.
                session.execute(
                    delete(ResearchReport).where(ResearchReport.job_id == job_id)
                )

                session.execute(delete(ResearchJob).where(ResearchJob.id == job_id))

                session.execute(
                    delete(Instrument).where(Instrument.id == instrument_id)
                )


def claim_in_worker(
    engine: Engine,
    barrier: Barrier,
    worker_id: str,
) -> UUID | None:
    """Attempt a claim in an independent database transaction."""
    with Session(engine) as session:
        barrier.wait(timeout=10)

        with session.begin():
            job = ResearchJobRepository(session).claim_next(
                worker_id=worker_id,
                lease_seconds=60,
            )

            return job.id if job is not None else None


def test_two_workers_cannot_claim_same_job(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Only one worker may claim the available job."""
    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                claim_in_worker,
                test_engine,
                barrier,
                f"worker-{index}",
            )
            for index in range(2)
        ]

        results = [future.result() for future in futures]

    assert results.count(committed_job) == 1
    assert results.count(None) == 1

    with Session(test_engine) as session:
        job = session.scalar(select(ResearchJob).where(ResearchJob.id == committed_job))

        assert job is not None
        assert job.status == "running"
        assert job.attempt_count == 1
        assert job.locked_by in {"worker-0", "worker-1"}
        assert job.lease_token is not None


def prepare_running_job(
    engine: Engine,
    job_id: UUID,
    *,
    expired: bool,
) -> UUID:
    """Simulate a running job with a valid or expired lease."""
    lease_token = uuid4()
    now = datetime.now(timezone.utc)

    with Session(engine) as session:
        with session.begin():
            job = session.get(ResearchJob, job_id)

            assert job is not None
            assert job.status == "queued"

            # Simulate a previous successful worker claim.
            job.status = "running"
            job.attempt_count = 1
            job.locked_by = "worker-original"
            job.lease_token = lease_token
            job.started_at = now

            if expired:
                job.lease_expires_at = now - timedelta(seconds=30)
            else:
                job.lease_expires_at = now + timedelta(minutes=5)

    return lease_token


def recover_in_worker(
    engine: Engine,
    barrier: Barrier,
    job_id: UUID,
) -> list[UUID]:
    """Recover a specific expired job using an independent session."""
    with Session(engine) as session:
        # Start both recovery workers at approximately the same time.
        barrier.wait(timeout=10)

        with session.begin():
            repository = ResearchJobRepository(session)

            return repository.recover_expired_jobs(
                job_id=job_id,
                retry_delay_seconds=60,
            )


def test_two_workers_cannot_recover_same_job(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Concurrent recovery must process an expired job only once."""
    prepare_running_job(
        test_engine,
        committed_job,
        expired=True,
    )

    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                recover_in_worker,
                test_engine,
                barrier,
                committed_job,
            )
            for _ in range(2)
        ]

        results = [future.result() for future in futures]

    # Exactly one recovery transaction should process this job.
    assert sum(committed_job in recovered for recovered in results) == 1

    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        assert job is not None
        assert job.status == "queued"
        assert job.attempt_count == 1
        assert job.locked_by is None
        assert job.lease_token is None
        assert job.lease_expires_at is None
        assert job.next_attempt_at is not None


def test_old_worker_cannot_renew_after_recovery(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Recovery must invalidate credentials from the previous lease."""
    old_token = prepare_running_job(
        test_engine,
        committed_job,
        expired=True,
    )

    # Recover and commit through one independent connection.
    with Session(test_engine) as session:
        with session.begin():
            repository = ResearchJobRepository(session)

            recovered = repository.recover_expired_jobs(
                job_id=committed_job,
                retry_delay_seconds=60,
            )

            assert recovered == [committed_job]

    # The original worker uses its previous ownership credentials.
    with Session(test_engine) as session:
        with session.begin():
            repository = ResearchJobRepository(session)

            renewed = repository.renew_lease(
                job_id=committed_job,
                worker_id="worker-original",
                lease_token=old_token,
            )

            assert renewed is False

    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        assert job is not None
        assert job.status == "queued"
        assert job.lease_token is None
        assert job.attempt_count == 1


def test_active_job_is_not_recovered_from_another_connection(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Recovery must leave a valid running lease unchanged."""
    original_token = prepare_running_job(
        test_engine,
        committed_job,
        expired=False,
    )

    with Session(test_engine) as session:
        with session.begin():
            repository = ResearchJobRepository(session)

            recovered = repository.recover_expired_jobs(
                job_id=committed_job,
            )

            assert recovered == []

    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        assert job is not None
        assert job.status == "running"
        assert job.locked_by == "worker-original"
        assert job.lease_token == original_token
        assert job.attempt_count == 1


def finalize_in_worker(
    engine: Engine,
    barrier: Barrier,
    job_id: UUID,
    lease_token: UUID,
) -> str:
    """Attempt job finalization in an independent transaction."""
    report_input = ResearchReportInput(
        report_content={"summary": "Concurrency test research"},
        evidence_manifest={"sources": []},
        model_info={"model": "test-model"},
        quality_status="limited",
        input_tokens=100,
        output_tokens=50,
        estimated_cost_usd=Decimal("0.00250000"),
    )

    # Start both worker operations at approximately the same time.
    barrier.wait(timeout=10)

    try:
        with Session(engine) as session:
            with session.begin():
                service = ResearchJobFinalizationService(session)
                service.finalize(
                    job_id=job_id,
                    worker_id="worker-original",
                    lease_token=lease_token,
                    report=report_input,
                )

        return "completed"

    except ResearchJobOwnershipError:
        return "rejected"


def test_two_workers_cannot_finalize_same_job(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Verify that concurrent finalization publishes one report."""
    token = prepare_running_job(
        test_engine,
        committed_job,
        expired=False,
    )

    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                finalize_in_worker,
                test_engine,
                barrier,
                committed_job,
                token,
            )
            for _ in range(2)
        ]

        results = [future.result(timeout=20) for future in futures]

    assert sorted(results) == ["completed", "rejected"]

    # Read the committed state using a new database session.
    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        reports = session.scalars(
            select(ResearchReport).where(ResearchReport.job_id == committed_job)
        ).all()

        assert job is not None
        assert job.status == "completed"
        assert job.locked_by is None
        assert job.lease_token is None
        assert job.lease_expires_at is None
        assert job.finished_at is not None

        assert len(reports) == 1
        assert reports[0].quality_status == "limited"


def test_expired_finalization_competes_with_recovery(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """An expired worker cannot publish while recovery is running."""
    expired_token = prepare_running_job(
        test_engine,
        committed_job,
        expired=True,
    )

    barrier = Barrier(2)

    def recover_job() -> list[UUID]:
        """Recover the expired job in a separate transaction."""
        barrier.wait(timeout=10)

        with Session(test_engine) as session:
            with session.begin():
                repository = ResearchJobRepository(session)

                return repository.recover_expired_jobs(
                    job_id=committed_job,
                    retry_delay_seconds=60,
                )

    with ThreadPoolExecutor(max_workers=2) as executor:
        finalize_future = executor.submit(
            finalize_in_worker,
            test_engine,
            barrier,
            committed_job,
            expired_token,
        )

        recover_future = executor.submit(recover_job)

        finalize_result = finalize_future.result(timeout=20)
        recovered_jobs = recover_future.result(timeout=20)

    assert finalize_result == "rejected"

    # Recovery can skip a row locked by finalization.
    assert recovered_jobs in ([], [committed_job])

    # Once both workers finish, retry recovery if necessary.
    with Session(test_engine) as session:
        with session.begin():
            repository = ResearchJobRepository(session)

            second_pass = repository.recover_expired_jobs(
                job_id=committed_job,
                retry_delay_seconds=60,
            )

    # Exactly one recovery pass must process the expired job.
    if recovered_jobs:
        assert second_pass == []
    else:
        assert second_pass == [committed_job]

    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        reports = session.scalars(
            select(ResearchReport).where(ResearchReport.job_id == committed_job)
        ).all()

        assert job is not None
        assert job.status == "queued"
        assert job.locked_by is None
        assert job.lease_token is None
        assert job.lease_expires_at is None
        assert job.attempt_count == 1
        assert job.next_attempt_at is not None

        # The expired worker must not create any report.
        assert reports == []


def test_recovery_skips_job_during_active_renewal(
    test_engine: Engine,
    committed_job: UUID,
) -> None:
    """Verify recovery cannot interfere with an active lease renewal."""
    token = prepare_running_job(
        test_engine,
        committed_job,
        expired=False,
    )

    renewal_holds_lock = Event()
    release_renewal = Event()

    def renew_with_lock_held() -> bool:
        """Renew ownership while keeping the transaction open."""
        with Session(test_engine) as session:
            with session.begin():
                repository = ResearchJobRepository(session)

                renewed = repository.renew_lease(
                    job_id=committed_job,
                    worker_id="worker-original",
                    lease_token=token,
                    lease_seconds=600,
                )

                # Signal that the UPDATE has acquired the row lock.
                renewal_holds_lock.set()

                if not release_renewal.wait(timeout=10):
                    raise TimeoutError("Renewal release timed out")

            return renewed

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(renew_with_lock_held)

        try:
            assert renewal_holds_lock.wait(timeout=10)

            # This uses another connection while renewal holds the lock.
            with Session(test_engine) as session:
                with session.begin():
                    repository = ResearchJobRepository(session)

                    recovered = repository.recover_expired_jobs(
                        job_id=committed_job,
                    )

            assert recovered == []

        finally:
            # Always release the renewal transaction.
            release_renewal.set()

        assert future.result(timeout=10) is True

    # Read the state after the renewal transaction commits.
    with Session(test_engine) as session:
        job = session.get(ResearchJob, committed_job)

        assert job is not None
        assert job.status == "running"
        assert job.locked_by == "worker-original"
        assert job.lease_token == token
        assert job.lease_expires_at is not None
        assert job.attempt_count == 1
