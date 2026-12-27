"""Integration tests for economic refresh operations."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.models.economic_refresh import EconomicRefreshUnit
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)

REQUEST_START = datetime(2026, 2, 1, tzinfo=UTC)

REQUEST_END = datetime(2026, 2, 11, tzinfo=UTC)


@pytest.fixture
def repository(db_session: Session):
    """Gumawa ng repository gamit ang test database."""

    return EconomicRefreshOperationRepository(db_session)


def enqueue_operation(repository):
    """Gumawa ng synthetic refresh operation."""

    return repository.enqueue(
        requested_start=REQUEST_START,
        requested_end=REQUEST_END,
    )


def add_ready_unit(
    db_session: Session,
    operation_id: int,
):
    """Gumawa ng pending unit para maging eligible ang operation."""

    source = EconomicSource(
        code="test_refresh_provider",
        name="Test Refresh Provider",
        is_active=True,
    )

    db_session.add(source)
    db_session.flush()

    unit = EconomicRefreshUnit(
        operation_id=operation_id,
        source_id=source.id,
        capability="calendar",
        requested_start=REQUEST_START,
        requested_end=REQUEST_END,
        status="pending",
        max_attempts=3,
    )

    db_session.add(unit)
    db_session.flush()

    return unit


@pytest.fixture
def ready_operation(
    db_session,
    repository,
):
    """Gumawa ng operation na may pending refresh unit."""

    operation, _ = enqueue_operation(repository)

    add_ready_unit(
        db_session,
        operation.id,
    )

    return operation


@pytest.fixture
def claimed_operation(
    repository,
    ready_operation,
):
    """Gumawa ng operation na pag-aari ng test worker."""

    operation = repository.claim_next(
        worker_id="worker-a",
        lease_seconds=60,
    )

    assert operation is not None
    assert operation.id == ready_operation.id

    return operation


class TestEconomicRefreshOperationRepository:
    """Mga integration test para sa refresh ownership."""

    def test_enqueue_operation(
        self,
        repository,
    ):
        """Dapat makagawa ng pending operation."""

        operation, created = enqueue_operation(repository)

        assert created is True
        assert operation.status == "pending"
        assert operation.worker_id is None
        assert operation.lease_token is None
        assert operation.lease_expires_at is None

    def test_get_active_operation(
        self,
        repository,
    ):
        """Dapat makuha ang active operation."""

        operation, _ = enqueue_operation(repository)

        active = repository.get_active()

        assert active is not None
        assert active.id == operation.id

    def test_duplicate_enqueue(
        self,
        repository,
    ):
        """Hindi dapat gumawa ng duplicate active operation."""

        first, _ = enqueue_operation(repository)

        second, created = enqueue_operation(repository)

        assert created is False
        assert second.id == first.id

    def test_conflicting_refresh_range(
        self,
        repository,
    ):
        """Dapat tanggihan ang magkaibang active date range."""

        enqueue_operation(repository)

        with pytest.raises(EconomicDataConflictError):
            repository.enqueue(
                requested_start=REQUEST_START,
                requested_end=REQUEST_END + timedelta(days=1),
            )

    def test_invalid_requested_range(
        self,
        repository,
    ):
        """Dapat tanggihan ang invalid request period."""

        with pytest.raises(InvalidEconomicContractError):
            repository.enqueue(
                requested_start=REQUEST_END,
                requested_end=REQUEST_START,
            )

    def test_reject_naive_datetime(
        self,
        repository,
    ):
        """Dapat timezone-aware ang request timestamps."""

        with pytest.raises(InvalidEconomicContractError):
            repository.enqueue(
                requested_start=datetime(2026, 2, 1),
                requested_end=REQUEST_END,
            )

    def test_claim_operation_without_units(
        self,
        repository,
    ):
        """Hindi dapat i-claim ang operation na walang work units."""

        enqueue_operation(repository)

        result = repository.claim_next(
            worker_id="worker-a",
            lease_seconds=60,
        )

        assert result is None

    def test_claim_pending_operation(
        self,
        repository,
        ready_operation,
    ):
        """Dapat ma-claim ang eligible pending operation."""

        claimed = repository.claim_next(
            worker_id="worker-a",
            lease_seconds=60,
        )

        assert claimed is not None
        assert claimed.id == ready_operation.id
        assert claimed.status == "running"
        assert claimed.worker_id == "worker-a"
        assert claimed.lease_token is not None
        assert claimed.lease_expires_at is not None
        assert claimed.started_at is not None

    def test_running_operation_not_claimable(
        self,
        repository,
        claimed_operation,
    ):
        """Hindi dapat ma-claim muli ang running operation."""

        second_claim = repository.claim_next(
            worker_id="worker-b",
            lease_seconds=60,
        )

        assert second_claim is None
        assert claimed_operation.worker_id == "worker-a"

    def test_require_valid_ownership(
        self,
        repository,
        claimed_operation,
    ):
        """Dapat tanggapin ang tamang worker at lease token."""

        result = repository.require_owned(
            operation_id=claimed_operation.id,
            worker_id="worker-a",
            lease_token=claimed_operation.lease_token,
        )

        assert result.id == claimed_operation.id

    def test_reject_wrong_worker(
        self,
        repository,
        claimed_operation,
    ):
        """Dapat tanggihan ang ibang worker."""

        with pytest.raises(EconomicRefreshOwnershipError):
            repository.require_owned(
                operation_id=claimed_operation.id,
                worker_id="worker-b",
                lease_token=claimed_operation.lease_token,
            )

    def test_reject_wrong_lease_token(
        self,
        repository,
        claimed_operation,
    ):
        """Dapat tanggihan ang maling fencing token."""

        with pytest.raises(EconomicRefreshOwnershipError):
            repository.require_owned(
                operation_id=claimed_operation.id,
                worker_id="worker-a",
                lease_token=uuid4(),
            )

    def test_renew_valid_lease(
        self,
        repository,
        claimed_operation,
    ):
        """Dapat ma-extend ang valid worker lease."""

        original_expiry = claimed_operation.lease_expires_at

        original_token = claimed_operation.lease_token

        renewed = repository.renew_lease(
            operation_id=claimed_operation.id,
            worker_id="worker-a",
            lease_token=original_token,
            lease_seconds=120,
        )

        assert renewed.lease_expires_at > original_expiry
        assert renewed.lease_token == original_token

    def test_renewal_does_not_shorten_lease(
        self,
        repository,
        claimed_operation,
    ):
        """Hindi dapat paikliin ang existing valid lease."""

        original_expiry = claimed_operation.lease_expires_at

        renewed = repository.renew_lease(
            operation_id=claimed_operation.id,
            worker_id="worker-a",
            lease_token=claimed_operation.lease_token,
            lease_seconds=1,
        )

        assert renewed.lease_expires_at >= original_expiry

    def test_reject_expired_ownership(
        self,
        db_session,
        repository,
        claimed_operation,
    ):
        """Dapat tanggihan ang worker na expired na ang lease."""

        now = db_session.scalar(select(func.clock_timestamp()))

        claimed_operation.lease_expires_at = now - timedelta(seconds=1)

        db_session.flush()

        with pytest.raises(EconomicRefreshOwnershipError):
            repository.require_owned(
                operation_id=claimed_operation.id,
                worker_id="worker-a",
                lease_token=claimed_operation.lease_token,
            )

    def test_reject_expired_lease_renewal(
        self,
        db_session,
        repository,
        claimed_operation,
    ):
        """Hindi maaaring buhayin ng worker ang expired lease."""

        now = db_session.scalar(select(func.clock_timestamp()))

        claimed_operation.lease_expires_at = now - timedelta(seconds=1)

        db_session.flush()

        with pytest.raises(EconomicRefreshOwnershipError):
            repository.renew_lease(
                operation_id=claimed_operation.id,
                worker_id="worker-a",
                lease_token=claimed_operation.lease_token,
                lease_seconds=60,
            )

    def test_detect_expired_operation(
        self,
        db_session,
        repository,
        claimed_operation,
    ):
        """Dapat mahanap ang operation na kailangan ng recovery."""

        now = db_session.scalar(select(func.clock_timestamp()))

        claimed_operation.lease_expires_at = now - timedelta(seconds=1)

        db_session.flush()

        expired = repository.lock_expired()

        assert expired is not None
        assert expired.id == claimed_operation.id

        # Detection lamang, hindi pa recovery.
        assert expired.status == "running"

    def test_ignore_valid_lease_in_recovery(
        self,
        repository,
        claimed_operation,
    ):
        """Hindi dapat galawin ang operation na valid pa."""

        result = repository.lock_expired()

        assert result is None

    def test_expired_running_operation_not_claimable(
        self,
        db_session,
        repository,
        claimed_operation,
    ):
        """Dapat dumaan muna sa recovery ang expired operation."""

        now = db_session.scalar(select(func.clock_timestamp()))

        claimed_operation.lease_expires_at = now - timedelta(seconds=1)

        db_session.flush()

        result = repository.claim_next(
            worker_id="worker-b",
            lease_seconds=60,
        )

        assert result is None

    def test_retry_wait_claim_after_due_time(
        self,
        db_session,
        repository,
    ):
        """Dapat ma-claim ang retry unit kapag due na ito."""

        operation, _ = enqueue_operation(repository)

        unit = add_ready_unit(
            db_session,
            operation.id,
        )

        claimed = repository.claim_next(
            worker_id="worker-a",
            lease_seconds=60,
        )

        assert claimed is not None

        old_token = claimed.lease_token
        original_started_at = claimed.started_at

        now = db_session.scalar(select(func.clock_timestamp()))

        # Synthetic retry state para sa claim eligibility test.
        claimed.status = "retry_wait"
        claimed.worker_id = None
        claimed.lease_token = None
        claimed.lease_expires_at = None

        unit.status = "retry_wait"
        unit.next_retry_at = now + timedelta(minutes=5)

        db_session.flush()

        assert (
            repository.claim_next(
                worker_id="worker-b",
                lease_seconds=60,
            )
            is None
        )

        unit.next_retry_at = now - timedelta(seconds=1)

        db_session.flush()

        reclaimed = repository.claim_next(
            worker_id="worker-b",
            lease_seconds=60,
        )

        assert reclaimed is not None
        assert reclaimed.worker_id == "worker-b"
        assert reclaimed.lease_token != old_token
        assert reclaimed.started_at == original_started_at

        # Hindi na dapat tanggapin ang lumang fencing token.
        with pytest.raises(EconomicRefreshOwnershipError):
            repository.require_owned(
                operation_id=reclaimed.id,
                worker_id="worker-a",
                lease_token=old_token,
            )

    @pytest.mark.parametrize(
        "lease_seconds",
        [0, -1, 3601, True],
    )
    def test_invalid_lease_duration(
        self,
        repository,
        ready_operation,
        lease_seconds,
    ):
        """Dapat tanggihan ang invalid lease duration."""

        with pytest.raises(InvalidEconomicContractError):
            repository.claim_next(
                worker_id="worker-a",
                lease_seconds=lease_seconds,
            )

    @pytest.mark.parametrize(
        "worker_id",
        ["", "   ", "a" * 101],
    )
    def test_invalid_worker_id(
        self,
        repository,
        ready_operation,
        worker_id,
    ):
        """Dapat valid ang worker identity."""

        with pytest.raises(InvalidEconomicContractError):
            repository.claim_next(
                worker_id=worker_id,
                lease_seconds=60,
            )
