"""Persistence repository for refresh units and import attempts."""

import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicRefreshOwnershipError,
    EconomicRefreshUnavailableError,
    InvalidEconomicContractError,
)
from app.models.economic_context import EconomicSource
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)

ALLOWED_CAPABILITIES = frozenset(
    {
        "calendar",
        "observations",
        "news",
    }
)

MAX_DATABASE_INTEGER = 2_147_483_647

AttemptStatus = Literal[
    "completed",
    "partial",
    "failed",
]


@dataclass(frozen=True, slots=True)
class ImportOutcomeCounts:
    """Naglalaman ng classified results ng isang import attempt."""

    received_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    revision_count: int = 0
    rejected_count: int = 0
    conflict_count: int = 0

    def __post_init__(self) -> None:
        """Tiyaking valid at consistent ang import counters."""

        for name, value in asdict(self).items():
            if type(value) is not int or not 0 <= value <= MAX_DATABASE_INTEGER:
                raise InvalidEconomicContractError(f"Invalid import counter: {name}.")

        classified_count = (
            self.inserted_count
            + self.duplicate_count
            + self.revision_count
            + self.rejected_count
            + self.conflict_count
        )

        if self.received_count != classified_count:
            raise InvalidEconomicContractError(
                "Received count must equal the total classified record outcomes."
            )

    @property
    def accepted_count(self) -> int:
        """Kunin ang kabuuang accepted record outcomes."""

        return self.inserted_count + self.duplicate_count + self.revision_count


class EconomicRefreshUnitRepository:
    """Namamahala sa refresh units at kanilang import attempts."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang database session at operation repository."""

        self.session = session
        self.operations = EconomicRefreshOperationRepository(session)

    def _database_now(self) -> datetime:
        """Kunin ang aktuwal na oras mula sa PostgreSQL."""

        current_time = self.session.scalar(select(func.clock_timestamp()))

        if not isinstance(current_time, datetime):
            raise RuntimeError("Database clock could not be retrieved.")

        return current_time.astimezone(UTC)

    def get_unit(
        self,
        unit_id: int,
    ) -> EconomicRefreshUnit | None:
        """Kunin ang isang refresh unit gamit ang database ID."""

        return self.session.get(
            EconomicRefreshUnit,
            unit_id,
            populate_existing=True,
        )

    def get_attempt(
        self,
        attempt_id: int,
    ) -> EconomicImportAttempt | None:
        """Kunin ang import attempt gamit ang database ID."""

        return self.session.get(
            EconomicImportAttempt,
            attempt_id,
            populate_existing=True,
        )

    def list_units(
        self,
        operation_id: int,
    ) -> list[EconomicRefreshUnit]:
        """Kunin ang lahat ng units ng refresh operation."""

        statement = (
            select(EconomicRefreshUnit)
            .where(EconomicRefreshUnit.operation_id == operation_id)
            .order_by(EconomicRefreshUnit.id)
            .execution_options(populate_existing=True)
        )

        return list(self.session.scalars(statement).all())

    def list_attempts(
        self,
        unit_id: int,
    ) -> list[EconomicImportAttempt]:
        """Kunin ang historical attempts ng isang unit."""

        statement = (
            select(EconomicImportAttempt)
            .where(EconomicImportAttempt.unit_id == unit_id)
            .order_by(EconomicImportAttempt.attempt_number)
            .execution_options(populate_existing=True)
        )

        return list(self.session.scalars(statement).all())

    def add_unit(
        self,
        *,
        operation_id: int,
        source_id: int,
        capability: str,
        requested_start: datetime,
        requested_end: datetime,
        max_attempts: int = 3,
    ) -> tuple[EconomicRefreshUnit, bool]:
        """Magdagdag ng unique unit sa pending operation."""

        if capability not in ALLOWED_CAPABILITIES:
            raise InvalidEconomicContractError("Invalid economic refresh capability.")

        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise InvalidEconomicContractError(
                "Maximum attempts must be between 1 and 3."
            )

        if requested_start.utcoffset() is None or requested_end.utcoffset() is None:
            raise InvalidEconomicContractError(
                "Refresh unit timestamps must be timezone-aware."
            )

        start = requested_start.astimezone(UTC)
        end = requested_end.astimezone(UTC)

        if start >= end:
            raise InvalidEconomicContractError("Invalid refresh unit date range.")

        # I-lock muna ang parent operation bago magdagdag ng unit.
        operation_statement = (
            select(EconomicRefreshOperation)
            .where(EconomicRefreshOperation.id == operation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        operation = self.session.scalar(operation_statement)

        if operation is None:
            raise InvalidEconomicContractError(
                "Economic refresh operation does not exist."
            )

        if operation.status != "pending":
            raise EconomicDataConflictError(
                "Refresh units can only be added to pending operations."
            )

        if start < operation.requested_start or end > operation.requested_end:
            raise InvalidEconomicContractError(
                "Refresh unit range exceeds its operation range."
            )

        source = self.session.get(
            EconomicSource,
            source_id,
            populate_existing=True,
        )

        if source is None or not source.is_active:
            raise EconomicRefreshUnavailableError(
                "Refresh unit requires an active economic source."
            )

        statement = (
            insert(EconomicRefreshUnit)
            .values(
                operation_id=operation_id,
                source_id=source_id,
                capability=capability,
                requested_start=start,
                requested_end=end,
                max_attempts=max_attempts,
                status="pending",
            )
            .on_conflict_do_nothing()
            .returning(EconomicRefreshUnit.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            unit = self.get_unit(inserted_id)

            if unit is None:
                raise RuntimeError("Inserted refresh unit could not be loaded.")

            return unit, True

        # Hanapin ang existing unit kapag may duplicate identity.
        existing_statement = select(EconomicRefreshUnit).where(
            EconomicRefreshUnit.operation_id == operation_id,
            EconomicRefreshUnit.source_id == source_id,
            EconomicRefreshUnit.capability == capability,
            EconomicRefreshUnit.requested_start == start,
            EconomicRefreshUnit.requested_end == end,
        )

        existing = self.session.scalar(existing_statement)

        if existing is None:
            raise EconomicDataConflictError(
                "Conflicting refresh unit could not be loaded."
            )

        if existing.max_attempts != max_attempts:
            raise EconomicDataConflictError(
                "Existing refresh unit has a different retry limit."
            )

        return existing, False

    def start_next(
        self,
        *,
        operation_id: int,
        worker_id: str,
        lease_token: UUID,
    ) -> (
        tuple[
            EconomicRefreshUnit,
            EconomicImportAttempt,
        ]
        | None
    ):
        """Simulan ang susunod na eligible unit at import attempt."""

        self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        # Sequential lamang ang pag-process ng units.
        running_unit_id = self.session.scalar(
            select(EconomicRefreshUnit.id)
            .where(
                EconomicRefreshUnit.operation_id == operation_id,
                EconomicRefreshUnit.status == "running",
            )
            .limit(1)
        )

        if running_unit_id is not None:
            raise EconomicDataConflictError(
                "The operation already has a running refresh unit."
            )

        statement = (
            select(EconomicRefreshUnit)
            .where(
                EconomicRefreshUnit.operation_id == operation_id,
                or_(
                    EconomicRefreshUnit.status == "pending",
                    and_(
                        EconomicRefreshUnit.status == "retry_wait",
                        EconomicRefreshUnit.next_retry_at <= func.clock_timestamp(),
                    ),
                ),
            )
            .order_by(EconomicRefreshUnit.id)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        unit = self.session.scalar(statement)

        if unit is None:
            return None

        # Bilangin ang attempts gamit ang historical attempt number.
        last_attempt_number = self.session.scalar(
            select(func.max(EconomicImportAttempt.attempt_number)).where(
                EconomicImportAttempt.unit_id == unit.id
            )
        )

        attempt_number = (last_attempt_number or 0) + 1

        if attempt_number > unit.max_attempts:
            raise EconomicDataConflictError(
                "Refresh unit has exhausted its maximum attempts."
            )

        active_attempt_id = self.session.scalar(
            select(EconomicImportAttempt.id)
            .where(
                EconomicImportAttempt.unit_id == unit.id,
                EconomicImportAttempt.status == "running",
            )
            .limit(1)
        )

        if active_attempt_id is not None:
            raise EconomicDataConflictError(
                "Refresh unit already has a running import attempt."
            )

        # I-check muli ang ownership bago baguhin ang state.
        self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        unit.status = "running"
        unit.next_retry_at = None

        attempt = EconomicImportAttempt(
            unit_id=unit.id,
            attempt_number=attempt_number,
            execution_token=uuid4(),
            status="running",
            started_at=self._database_now(),
        )

        self.session.add(attempt)
        self.session.flush()

        return unit, attempt

    def require_running_attempt(
        self,
        *,
        operation_id: int,
        unit_id: int,
        attempt_id: int,
        worker_id: str,
        lease_token: UUID,
        execution_token: UUID,
    ) -> tuple[
        EconomicRefreshUnit,
        EconomicImportAttempt,
    ]:
        """I-validate ang operation, unit at attempt ownership."""

        # Palaging operation muna ang unang row lock.
        self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        unit_statement = (
            select(EconomicRefreshUnit)
            .where(
                EconomicRefreshUnit.id == unit_id,
                EconomicRefreshUnit.operation_id == operation_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        unit = self.session.scalar(unit_statement)

        if unit is None or unit.status != "running":
            raise EconomicRefreshOwnershipError(
                "Refresh unit is not owned by this execution."
            )

        attempt_statement = (
            select(EconomicImportAttempt)
            .where(
                EconomicImportAttempt.id == attempt_id,
                EconomicImportAttempt.unit_id == unit_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        attempt = self.session.scalar(attempt_statement)

        if (
            attempt is None
            or attempt.status != "running"
            or attempt.execution_token != execution_token
        ):
            raise EconomicRefreshOwnershipError(
                "Economic import attempt is no longer active "
                "or its execution token is invalid."
            )

        # I-check ang lease pagkatapos makuha ang lahat ng locks.
        self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        return unit, attempt

    def _validate_outcome(
        self,
        *,
        status: AttemptStatus,
        counts: ImportOutcomeCounts,
        failure_code: str | None,
        error_message: str | None,
        retry_delay_seconds: int | None,
    ) -> None:
        """Tiyaking consistent ang outcome at retry decision."""

        if status not in {
            "completed",
            "partial",
            "failed",
        }:
            raise InvalidEconomicContractError("Invalid import attempt outcome.")

        if not isinstance(counts, ImportOutcomeCounts):
            raise InvalidEconomicContractError("Invalid import outcome counters.")

        if failure_code is not None:
            if (
                not isinstance(failure_code, str)
                or len(failure_code) > 50
                or re.fullmatch(
                    r"[a-z][a-z0-9_]*",
                    failure_code,
                )
                is None
            ):
                raise InvalidEconomicContractError("Invalid import failure code.")

        if error_message is not None:
            if (
                not isinstance(error_message, str)
                or not error_message.strip()
                or len(error_message) > 2000
                or "\x00" in error_message
            ):
                raise InvalidEconomicContractError("Invalid import error message.")

        if status == "completed":
            if (
                counts.rejected_count > 0
                or counts.conflict_count > 0
                or failure_code is not None
                or error_message is not None
            ):
                raise InvalidEconomicContractError(
                    "Completed attempts cannot contain "
                    "rejections, conflicts or failure metadata."
                )

        elif status == "partial":
            if counts.accepted_count == 0:
                raise InvalidEconomicContractError(
                    "Partial attempts require accepted records."
                )

            if (
                counts.rejected_count == 0
                and counts.conflict_count == 0
                and failure_code is None
            ):
                raise InvalidEconomicContractError(
                    "Partial attempts require a documented "
                    "reason for incomplete results."
                )

        elif status == "failed":
            if failure_code is None:
                raise InvalidEconomicContractError(
                    "Failed attempts require a failure code."
                )

            if counts.accepted_count > 0:
                raise InvalidEconomicContractError(
                    "Failed attempts cannot contain committed accepted outcomes."
                )

        if retry_delay_seconds is not None:
            if status != "failed":
                raise InvalidEconomicContractError(
                    "Only failed attempts may schedule retries."
                )

            if (
                type(retry_delay_seconds) is not int
                or not 1 <= retry_delay_seconds <= 3600
            ):
                raise InvalidEconomicContractError(
                    "Retry delay must be between 1 and 3600 seconds."
                )

    def finish_attempt(
        self,
        *,
        operation_id: int,
        unit_id: int,
        attempt_id: int,
        worker_id: str,
        lease_token: UUID,
        execution_token: UUID,
        status: AttemptStatus,
        counts: ImportOutcomeCounts,
        failure_code: str | None = None,
        error_message: str | None = None,
        retry_delay_seconds: int | None = None,
    ) -> tuple[
        EconomicRefreshUnit,
        EconomicImportAttempt,
    ]:
        """Tapusin ang attempt at i-update ang unit state."""

        self._validate_outcome(
            status=status,
            counts=counts,
            failure_code=failure_code,
            error_message=error_message,
            retry_delay_seconds=retry_delay_seconds,
        )

        unit, attempt = self.require_running_attempt(
            operation_id=operation_id,
            unit_id=unit_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            lease_token=lease_token,
            execution_token=execution_token,
        )

        now = self._database_now()

        # I-record ang final ingestion counters.
        for name, value in asdict(counts).items():
            setattr(
                attempt,
                name,
                value,
            )

        attempt.status = status
        attempt.failure_code = failure_code
        attempt.error_message = error_message
        attempt.completed_at = now

        # Walang retry schedule ang terminal units.
        unit.next_retry_at = None

        if status == "completed":
            unit.status = "completed"

        elif status == "partial":
            unit.status = "partial"

        # Mag-retry lamang kung pinayagan at may remaining attempts.
        elif (
            retry_delay_seconds is not None
            and attempt.attempt_number < unit.max_attempts
        ):
            unit.status = "retry_wait"
            unit.next_retry_at = now + timedelta(seconds=retry_delay_seconds)

        else:
            unit.status = "failed"

        self.session.flush()

        return unit, attempt
