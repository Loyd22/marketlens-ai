"""Read-only progress service for economic refresh operations."""

from collections import Counter

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import read_only_snapshot
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_context_query_repository import (
    EconomicContextQueryRepository,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
)
from app.schemas.economic_context_query import (
    MAX_DATABASE_ID,
)
from app.schemas.economic_refresh import (
    EconomicImportAttemptResponse,
    EconomicImportCountsResponse,
    EconomicRefreshProgressResponse,
    EconomicRefreshStatusResponse,
    EconomicRefreshUnitResponse,
)

# ============================================================
# Public application exceptions
# ============================================================


class EconomicRefreshOperationNotFoundError(LookupError):
    """Error kapag walang existing economic refresh operation."""


class InvalidStoredEconomicRefreshError(RuntimeError):
    """Error kapag inconsistent ang stored refresh information."""


# ============================================================
# Public failure messages
# ============================================================


PUBLIC_FAILURE_MESSAGES = {
    "provider_access_denied": (
        "Provider access was denied. Manual source review is required."
    ),
    "provider_rate_limited": (
        "Provider rate limit was reached. The source requires manual review."
    ),
    "provider_cooldown_required": ("The provider requires a cooldown period."),
    "provider_timeout": ("The provider request timed out."),
    "provider_connection_error": ("Unable to connect to the economic provider."),
    "provider_unavailable": ("The economic provider is temporarily unavailable."),
    "provider_temporary_failure": ("A temporary provider failure occurred."),
    "invalid_provider_response": ("The provider returned an invalid response."),
    "unsupported_provider_request": (
        "The provider request is unavailable or unsupported."
    ),
    "economic_data_conflict": ("Conflicting economic evidence was detected."),
    "invalid_economic_contract": ("Economic data failed validation."),
    "provider_non_retryable_error": ("The economic provider request failed."),
    "internal_ingestion_error": ("An internal economic ingestion error occurred."),
    "no_accepted_records": ("No usable records could be accepted."),
    "record_conflicts": ("Some records contained conflicting information."),
    "record_rejections": ("Some records did not pass data validation."),
    "partial_coverage": ("The provider returned incomplete coverage."),
    "worker_lease_expired": ("Worker ownership expired before processing finished."),
}


COUNT_FIELDS = (
    "received_count",
    "inserted_count",
    "duplicate_count",
    "revision_count",
    "rejected_count",
    "conflict_count",
)


TERMINAL_STATUSES = frozenset(
    {
        "completed",
        "partial",
        "failed",
    }
)


class EconomicRefreshProgressService:
    """Namamahala sa public refresh progress snapshots."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Ihanda ang dedicated database session factory."""

        self._session_factory = session_factory

    # ========================================================
    # Import attempt mapping
    # ========================================================

    @staticmethod
    def _public_failure(
        attempt: EconomicImportAttempt,
    ) -> tuple[str | None, str | None]:
        """I-convert ang failure code sa safe public message."""

        code = attempt.failure_code

        if code is None:
            if attempt.status == "partial":
                return (
                    None,
                    "The import returned incomplete results.",
                )

            return None, None

        message = PUBLIC_FAILURE_MESSAGES.get(code)

        if message is None:
            # Huwag ilabas ang unrecognized internal diagnostics.
            return (
                "unknown_ingestion_failure",
                "An economic import issue occurred.",
            )

        return code, message

    @staticmethod
    def _attempt_counts(
        attempt: EconomicImportAttempt,
    ) -> EconomicImportCountsResponse:
        """I-convert ang persisted attempt counters."""

        return EconomicImportCountsResponse(
            **{
                field: getattr(
                    attempt,
                    field,
                )
                for field in COUNT_FIELDS
            }
        )

    def _attempt_response(
        self,
        attempt: EconomicImportAttempt,
    ) -> EconomicImportAttemptResponse:
        """Buuin ang public import attempt response."""

        failure_code, message = self._public_failure(attempt)

        return EconomicImportAttemptResponse(
            attempt_id=attempt.id,
            attempt_number=attempt.attempt_number,
            status=attempt.status,
            started_at=attempt.started_at,
            completed_at=attempt.completed_at,
            counts=self._attempt_counts(attempt),
            failure_code=failure_code,
            message=message,
            # Flag lamang; hindi inilalabas ang raw error details.
            has_diagnostic=(attempt.error_message is not None),
        )

    # ========================================================
    # Refresh unit mapping
    # ========================================================

    def _unit_response(
        self,
        unit: EconomicRefreshUnit,
        repository: EconomicRefreshUnitRepository,
    ) -> EconomicRefreshUnitResponse:
        """Buuin ang refresh unit kasama ang persisted attempts."""

        attempts = repository.list_attempts(unit.id)

        return EconomicRefreshUnitResponse(
            unit_id=unit.id,
            provider_code=unit.source.code,
            capability=unit.capability,
            requested_start=unit.requested_start,
            requested_end=unit.requested_end,
            status=unit.status,
            max_attempts=unit.max_attempts,
            next_retry_at=unit.next_retry_at,
            attempts=[self._attempt_response(attempt) for attempt in attempts],
        )

    # ========================================================
    # Operation accounting and progress
    # ========================================================

    @staticmethod
    def _aggregate_counts(
        units: list[EconomicRefreshUnitResponse],
    ) -> EconomicImportCountsResponse:
        """Pagsamahin ang outcome counters ng lahat ng attempts."""

        totals = {
            field: sum(
                getattr(
                    attempt.counts,
                    field,
                )
                for unit in units
                for attempt in unit.attempts
            )
            for field in COUNT_FIELDS
        }

        return EconomicImportCountsResponse(**totals)

    @staticmethod
    def _calculate_progress(
        units: list[EconomicRefreshUnitResponse],
    ) -> EconomicRefreshProgressResponse:
        """Kalkulahin ang progress mula sa persisted unit statuses."""

        statuses = Counter(unit.status for unit in units)

        return EconomicRefreshProgressResponse(
            total=len(units),
            pending=statuses["pending"],
            running=statuses["running"],
            retry_wait=statuses["retry_wait"],
            completed=statuses["completed"],
            partial=statuses["partial"],
            failed=statuses["failed"],
        )

    @staticmethod
    def _validate_terminal_status(
        operation: EconomicRefreshOperation,
        progress: EconomicRefreshProgressResponse,
    ) -> None:
        """Tiyaking consistent ang terminal operation status."""

        if operation.status not in TERMINAL_STATUSES:
            # Maaaring running pa bago matapos ang settlement.
            return

        if progress.finished != progress.total:
            raise InvalidStoredEconomicRefreshError(
                "Terminal operation contains unfinished units."
            )

        if progress.completed == progress.total:
            expected_status = "completed"

        elif progress.failed == progress.total:
            expected_status = "failed"

        else:
            expected_status = "partial"

        if operation.status != expected_status:
            raise InvalidStoredEconomicRefreshError(
                "Economic refresh terminal status is inconsistent."
            )

    def _build_snapshot(
        self,
        session: Session,
        operation: EconomicRefreshOperation,
    ) -> EconomicRefreshStatusResponse:
        """Buuin ang consistent operation progress snapshot."""

        repository = EconomicRefreshUnitRepository(session)

        stored_units = repository.list_units(operation.id)

        if not stored_units:
            raise InvalidStoredEconomicRefreshError(
                "Economic refresh operation has no units."
            )

        try:
            units = [
                self._unit_response(
                    unit,
                    repository,
                )
                for unit in stored_units
            ]

            progress = self._calculate_progress(units)

            counts = self._aggregate_counts(units)

            self._validate_terminal_status(
                operation,
                progress,
            )

            snapshot_at = EconomicContextQueryRepository(session).get_snapshot_at()

            return EconomicRefreshStatusResponse(
                operation_id=operation.id,
                snapshot_at=snapshot_at,
                status=operation.status,
                requested_start=operation.requested_start,
                requested_end=operation.requested_end,
                created_at=operation.created_at,
                started_at=operation.started_at,
                completed_at=operation.completed_at,
                progress=progress,
                counts=counts,
                units=units,
            )

        except ValidationError as error:
            raise InvalidStoredEconomicRefreshError(
                "Stored economic refresh information is invalid."
            ) from error

    # ========================================================
    # Public progress queries
    # ========================================================

    def get_status(
        self,
        operation_id: int,
    ) -> EconomicRefreshStatusResponse:
        """Kunin ang persisted status ng isang refresh operation."""

        if type(operation_id) is not int or not 1 <= operation_id <= MAX_DATABASE_ID:
            raise InvalidEconomicContractError("Invalid economic refresh operation ID.")

        with read_only_snapshot(self._session_factory) as session:
            repository = EconomicRefreshOperationRepository(session)

            operation = repository.get_by_id(operation_id)

            if operation is None:
                raise EconomicRefreshOperationNotFoundError(
                    "Economic refresh operation not found."
                )

            return self._build_snapshot(
                session,
                operation,
            )

    def get_active(
        self,
    ) -> EconomicRefreshStatusResponse | None:
        """Kunin ang kasalukuyang active refresh operation."""

        with read_only_snapshot(self._session_factory) as session:
            repository = EconomicRefreshOperationRepository(session)

            operation = repository.get_active()

            if operation is None:
                return None

            return self._build_snapshot(
                session,
                operation,
            )

    def get_latest(
        self,
    ) -> EconomicRefreshStatusResponse | None:
        """Kunin ang pinakabagong refresh operation result."""

        with read_only_snapshot(self._session_factory) as session:
            repository = EconomicRefreshOperationRepository(session)

            operation = repository.get_latest()

            if operation is None:
                return None

            return self._build_snapshot(
                session,
                operation,
            )
