from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.models.research_job import ResearchJob


class ResearchJobRepository:
    MAX_QUERY_LIMIT = 100

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, job_id: UUID) -> ResearchJob | None:
        """Retrieve a research job using its UUID."""
        return self.session.get(ResearchJob, job_id)

    def create(
        self,
        *,
        instrument_id: int,
        request_payload: dict,
        priority: int = 0,
    ) -> ResearchJob:
        """Create a queued research job."""
        if instrument_id <= 0:
            raise ValueError("instrument_id must be positive")

        if not isinstance(request_payload, dict):
            raise ValueError("request_payload must be an object")

        if not request_payload:
            raise ValueError("request_payload cannot be empty")

        if not isinstance(priority, int) or isinstance(priority, bool):
            raise ValueError("priority must be an integer")

        job = ResearchJob(
            id=uuid4(),
            instrument_id=instrument_id,
            status="queued",
            request_payload=request_payload,
            attempt_count=0,
            priority=priority,
        )

        self.session.add(job)
        self.session.flush()

        return job

    def list_queued(
        self,
        *,
        limit: int = 20,
    ) -> list[ResearchJob]:
        """List queued jobs in priority and creation order."""
        if not 1 <= limit <= self.MAX_QUERY_LIMIT:
            raise ValueError(f"limit must be between 1 and {self.MAX_QUERY_LIMIT}")

        statement = (
            select(ResearchJob)
            .where(ResearchJob.status == "queued")
            .order_by(
                ResearchJob.priority.desc(),
                ResearchJob.created_at.asc(),
                ResearchJob.id.asc(),
            )
            .limit(limit)
        )

        return list(self.session.scalars(statement).all())

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> ResearchJob | None:
        """Atomically claim one eligible research job for a worker."""
        if not worker_id or not worker_id.strip():
            raise ValueError("worker_id cannot be empty")

        worker_id = worker_id.strip()

        if len(worker_id) > 100:
            raise ValueError("worker_id cannot exceed 100 characters")

        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3600
        ):
            raise ValueError("lease_seconds must be an integer between 1 and 3600")

        # Select an eligible job using PostgreSQL's current clock.
        statement = (
            select(ResearchJob)
            .where(
                ResearchJob.status == "queued",
                ResearchJob.attempt_count < ResearchJob.max_attempts,
                or_(
                    ResearchJob.next_attempt_at.is_(None),
                    ResearchJob.next_attempt_at <= func.clock_timestamp(),
                ),
            )
            .order_by(
                ResearchJob.priority.desc(),
                ResearchJob.created_at.asc(),
                ResearchJob.id.asc(),
            )
            .with_for_update(skip_locked=True)
            .limit(1)
        )

        # Lock the selected job so another worker cannot claim it.
        job = self.session.scalar(statement)

        if job is None:
            return None

        # Read database time after acquiring the job lock.
        now = self.session.scalar(select(func.clock_timestamp()))

        # Assign ownership and update all claim fields atomically.
        job.status = "running"
        job.locked_by = worker_id
        job.lease_token = uuid4()
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.attempt_count += 1
        job.next_attempt_at = None

        # Record when the job first started executing.
        if job.started_at is None:
            job.started_at = now

        self.session.flush()

        return job

    def renew_lease(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        lease_token: UUID,
        lease_seconds: int = 60,
    ) -> bool:
        """Extend a research job lease only when ownership is still valid."""
        if not worker_id or not worker_id.strip():
            raise ValueError("worker_id cannot be empty")

        worker_id = worker_id.strip()

        if len(worker_id) > 100:
            raise ValueError("worker_id cannot exceed 100 characters")

        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3600
        ):
            raise ValueError("lease_seconds must be an integer between 1 and 3600")

        # Use PostgreSQL's clock for both ownership and expiration.
        database_now = func.clock_timestamp()

        statement = (
            update(ResearchJob)
            .where(
                ResearchJob.id == job_id,
                ResearchJob.status == "running",
                ResearchJob.locked_by == worker_id,
                ResearchJob.lease_token == lease_token,
                ResearchJob.lease_expires_at > database_now,
            )
            .values(
                # Never shorten an existing valid lease.
                lease_expires_at=func.greatest(
                    ResearchJob.lease_expires_at,
                    database_now + timedelta(seconds=lease_seconds),
                )
            )
            .returning(ResearchJob.id)
        )

        # A returned ID means the conditional UPDATE succeeded.
        renewed_id = self.session.scalar(statement)

        return renewed_id is not None

    def recover_expired_jobs(
        self,
        *,
        job_id: UUID | None = None,
        limit: int = 100,
        retry_delay_seconds: int = 30,
    ) -> list[UUID]:
        """Recover expired jobs using PostgreSQL's authoritative clock."""
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise ValueError("limit must be between 1 and 100")

        if (
            isinstance(retry_delay_seconds, bool)
            or not isinstance(retry_delay_seconds, int)
            or not 0 <= retry_delay_seconds <= 3600
        ):
            raise ValueError("retry_delay_seconds must be between 0 and 3600")

        # Find expired running jobs and lock them for recovery.
        conditions = [
            ResearchJob.status == "running",
            ResearchJob.lease_expires_at <= func.clock_timestamp(),
        ]

        if job_id is not None:
            conditions.append(ResearchJob.id == job_id)

        statement = (
            select(ResearchJob)
            .where(*conditions)
            .order_by(
                ResearchJob.lease_expires_at.asc(),
                ResearchJob.id.asc(),
            )
            .with_for_update(skip_locked=True)
            .limit(limit)
        )

        jobs = list(self.session.scalars(statement).all())

        if not jobs:
            return []

        # Read database time after acquiring row locks.
        now = self.session.scalar(select(func.clock_timestamp()))

        recovered_ids = []

        for job in jobs:
            # Invalidate ownership from the expired worker.
            job.locked_by = None
            job.lease_token = None
            job.lease_expires_at = None

            job.last_error = "Research job lease expired before completion"

            if job.attempt_count < job.max_attempts:
                # Requeue without consuming an extra attempt.
                job.status = "queued"
                job.next_attempt_at = now + timedelta(seconds=retry_delay_seconds)
                job.finished_at = None
            else:
                # Mark the job failed after exhausting its attempts.
                job.status = "failed"
                job.next_attempt_at = None
                job.finished_at = now

            recovered_ids.append(job.id)

        # Flush changes without committing the caller's transaction.
        self.session.flush()

        return recovered_ids
