from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.repositories.instrument_repository import (
    InstrumentRepository,
)
from app.repositories.research_job_repository import (
    ResearchJobRepository,
)


@pytest.fixture
def instrument_id(db_session):
    suffix = uuid4().hex[:8]

    instrument = InstrumentRepository(db_session).add(
        symbol=f"TST/{suffix}",
        base_currency="TST",
        quote_currency="USD",
        display_name="Research Test Instrument",
    )

    return instrument.id


def test_create_and_retrieve_research_job(db_session, instrument_id):
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={
            "timeframe": "H1",
            "analysis_type": "technical",
        },
    )

    found = repository.get_by_id(job.id)

    assert found is not None
    assert found.id == job.id
    assert found.instrument_id == instrument_id
    assert found.status == "queued"
    assert found.attempt_count == 0


def test_create_research_job_with_priority(db_session, instrument_id):
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
        priority=5,
    )

    assert job.priority == 5


def test_list_queued_jobs_orders_by_priority(db_session, instrument_id):
    repository = ResearchJobRepository(db_session)

    low = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
        priority=1,
    )

    high = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H4"},
        priority=10,
    )

    queued = repository.list_queued(limit=100)
    queued_ids = [job.id for job in queued]

    assert high.id in queued_ids
    assert low.id in queued_ids
    assert queued_ids.index(high.id) < queued_ids.index(low.id)


def test_research_job_requires_nonempty_request(db_session, instrument_id):
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.create(
            instrument_id=instrument_id,
            request_payload={},
        )


def test_research_job_rejects_invalid_instrument_id(db_session):
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.create(
            instrument_id=0,
            request_payload={"timeframe": "H1"},
        )


def test_list_queued_rejects_invalid_limit(db_session):
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.list_queued(limit=0)


def test_worker_can_claim_queued_job(db_session, instrument_id):
    """A successful claim assigns ownership and increments attempts."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    claimed = repository.claim_next(
        worker_id="worker-test-1",
        lease_seconds=60,
    )

    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == "running"
    assert claimed.locked_by == "worker-test-1"
    assert claimed.lease_token is not None
    assert claimed.lease_expires_at is not None
    assert claimed.attempt_count == 1


def test_running_job_cannot_be_claimed_twice(db_session, instrument_id):
    """A running job is not eligible for a second claim."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    first_claim = repository.claim_next(
        worker_id="worker-a",
    )

    second_claim = repository.claim_next(
        worker_id="worker-b",
    )

    assert first_claim is not None
    assert first_claim.id == job.id
    assert second_claim is None


def test_future_retry_is_not_claimed(db_session, instrument_id):
    """Jobs scheduled for later must remain queued."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    job.next_attempt_at = datetime.now(timezone.utc) + timedelta(hours=1)

    db_session.flush()

    claimed = repository.claim_next(
        worker_id="worker-test",
    )

    assert claimed is None
    assert job.status == "queued"


def test_exhausted_job_is_not_claimed(db_session, instrument_id):
    """Jobs at their attempt limit cannot be claimed."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    job.attempt_count = job.max_attempts
    db_session.flush()

    claimed = repository.claim_next(
        worker_id="worker-test",
    )

    assert claimed is None


def test_invalid_worker_id_is_rejected(db_session):
    """Reject empty worker identifiers before querying PostgreSQL."""
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.claim_next(worker_id="")


def test_invalid_lease_duration_is_rejected(db_session):
    """Reject invalid lease durations."""
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.claim_next(
            worker_id="worker-test",
            lease_seconds=0,
        )


def test_valid_worker_can_renew_lease(db_session, instrument_id):
    """The active owner can renew an unexpired lease."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    claimed = repository.claim_next(
        worker_id="worker-a",
        lease_seconds=60,
    )

    assert claimed is not None
    assert claimed.id == job.id

    original_expiration = claimed.lease_expires_at
    token = claimed.lease_token

    renewed = repository.renew_lease(
        job_id=job.id,
        worker_id="worker-a",
        lease_token=token,
        lease_seconds=120,
    )

    db_session.refresh(job)

    assert renewed is True
    assert job.lease_expires_at > original_expiration
    assert job.lease_token == token
    assert job.attempt_count == 1


def test_different_worker_cannot_renew_lease(db_session, instrument_id):
    """Another worker cannot extend the current owner's lease."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    repository.claim_next(worker_id="worker-a")

    original_expiration = job.lease_expires_at

    renewed = repository.renew_lease(
        job_id=job.id,
        worker_id="worker-b",
        lease_token=job.lease_token,
    )

    db_session.refresh(job)

    assert renewed is False
    assert job.lease_expires_at == original_expiration


def test_wrong_token_cannot_renew_lease(db_session, instrument_id):
    """A stale or incorrect lease token must be rejected."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    repository.claim_next(worker_id="worker-a")

    renewed = repository.renew_lease(
        job_id=job.id,
        worker_id="worker-a",
        lease_token=uuid4(),
    )

    assert renewed is False


def test_expired_lease_cannot_be_renewed(db_session, instrument_id):
    """An expired worker cannot regain ownership by renewing."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    repository.claim_next(worker_id="worker-a")

    token = job.lease_token
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=10)

    job.lease_expires_at = expired_at
    db_session.flush()

    renewed = repository.renew_lease(
        job_id=job.id,
        worker_id="worker-a",
        lease_token=token,
    )

    db_session.refresh(job)

    assert renewed is False
    assert job.lease_expires_at == expired_at


def test_queued_job_cannot_renew_lease(db_session, instrument_id):
    """A job without an active claim cannot renew a lease."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    renewed = repository.renew_lease(
        job_id=job.id,
        worker_id="worker-a",
        lease_token=uuid4(),
    )

    assert renewed is False
    assert job.status == "queued"
    assert job.lease_expires_at is None


def test_invalid_renewal_duration_is_rejected(db_session):
    """Reject invalid lease durations before executing SQL."""
    repository = ResearchJobRepository(db_session)

    with pytest.raises(ValueError):
        repository.renew_lease(
            job_id=uuid4(),
            worker_id="worker-a",
            lease_token=uuid4(),
            lease_seconds=0,
        )


def create_expired_job(
    db_session,
    instrument_id,
    *,
    max_attempts=3,
):
    """Create a claimed job whose lease has already expired."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    job.max_attempts = max_attempts
    db_session.flush()

    claimed = repository.claim_next(
        worker_id="worker-a",
        lease_seconds=60,
    )

    assert claimed is not None
    assert claimed.id == job.id

    # Simulate a worker whose ownership period has ended.
    job.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.flush()

    return job


def test_expired_job_is_requeued(db_session, instrument_id):
    """Recover an expired job while execution attempts remain."""
    repository = ResearchJobRepository(db_session)
    job = create_expired_job(db_session, instrument_id)

    recovered = repository.recover_expired_jobs(job_id=job.id)

    db_session.refresh(job)

    assert recovered == [job.id]
    assert job.status == "queued"
    assert job.attempt_count == 1
    assert job.locked_by is None
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.next_attempt_at is not None
    assert job.last_error is not None


def test_exhausted_job_is_marked_failed(db_session, instrument_id):
    """Fail an expired job when its retry limit is reached."""
    repository = ResearchJobRepository(db_session)

    job = create_expired_job(
        db_session,
        instrument_id,
        max_attempts=1,
    )

    recovered = repository.recover_expired_jobs(job_id=job.id)

    db_session.refresh(job)

    assert recovered == [job.id]
    assert job.status == "failed"
    assert job.attempt_count == 1
    assert job.finished_at is not None
    assert job.next_attempt_at is None
    assert job.locked_by is None
    assert job.lease_token is None
    assert job.lease_expires_at is None


def test_active_lease_is_not_recovered(db_session, instrument_id):
    """Do not recover a worker whose lease is still valid."""
    repository = ResearchJobRepository(db_session)

    job = repository.create(
        instrument_id=instrument_id,
        request_payload={"timeframe": "H1"},
    )

    claimed = repository.claim_next(worker_id="worker-a")

    assert claimed is not None
    assert claimed.id == job.id

    original_token = claimed.lease_token

    recovered = repository.recover_expired_jobs(job_id=job.id)

    db_session.refresh(job)

    assert recovered == []
    assert job.status == "running"
    assert job.lease_token == original_token


def test_recovered_job_waits_for_retry_delay(db_session, instrument_id):
    """A requeued job cannot be claimed before its retry time."""
    repository = ResearchJobRepository(db_session)
    job = create_expired_job(db_session, instrument_id)

    repository.recover_expired_jobs(
        job_id=job.id,
        retry_delay_seconds=300,
    )

    next_claim = repository.claim_next(worker_id="worker-b")

    assert next_claim is None
    assert job.status == "queued"
    assert job.attempt_count == 1


def test_recovered_job_gets_new_lease_token(db_session, instrument_id):
    """A retry must issue new ownership credentials."""
    repository = ResearchJobRepository(db_session)
    job = create_expired_job(db_session, instrument_id)

    previous_token = job.lease_token

    repository.recover_expired_jobs(
        job_id=job.id,
        retry_delay_seconds=0,
    )

    claimed = repository.claim_next(worker_id="worker-b")

    assert claimed is not None
    assert claimed.id == job.id
    assert job.status == "running"
    assert job.attempt_count == 2
    assert job.lease_token != previous_token
    assert job.locked_by == "worker-b"

    # The old worker cannot renew ownership.
    assert (
        repository.renew_lease(
            job_id=job.id,
            worker_id="worker-a",
            lease_token=previous_token,
        )
        is False
    )


def test_recovery_rollback_restores_job_state(db_session, instrument_id):
    """A rolled-back recovery must not change durable job state."""
    repository = ResearchJobRepository(db_session)
    job = create_expired_job(db_session, instrument_id)

    original_token = job.lease_token
    original_expiration = job.lease_expires_at

    with pytest.raises(RuntimeError):
        with db_session.begin_nested():
            repository.recover_expired_jobs(job_id=job.id)
            raise RuntimeError("Simulated recovery failure")

    db_session.refresh(job)

    assert job.status == "running"
    assert job.lease_token == original_token
    assert job.lease_expires_at == original_expiration
    assert job.attempt_count == 1
