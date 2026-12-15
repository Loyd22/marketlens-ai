from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.market_data.contracts import MarketDataRequest

# Define PostgreSQL integer storage limits.
_MAX_BIGINT: Final[int] = 9_223_372_036_854_775_807
_MAX_INTEGER: Final[int] = 2_147_483_647


class ImportStatus(StrEnum):
    """Define the existing market data import lifecycle statuses."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class IngestionFailureCode(StrEnum):
    """Define machine-readable classifications for confirmed import failures."""

    # Temporary provider failures.
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_CONNECTION = "provider_connection"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_RATE_LIMITED = "provider_rate_limited"

    # Unsupported requests and invalid provider data.
    UNSUPPORTED_REQUEST = "unsupported_request"
    INVALID_PROVIDER_RESPONSE = "invalid_provider_response"
    PROVIDER_ERROR = "provider_error"

    # Financial data integrity failures.
    NORMALIZATION_FAILED = "normalization_failed"
    CORRECTION_REQUIRED = "correction_required"

    # Confirmed persistence and abandoned execution failures.
    PERSISTENCE_FAILED = "persistence_failed"
    EXECUTION_ABANDONED = "execution_abandoned"


@dataclass(frozen=True)
class IngestionExecutionContext:
    """Identify the historical window and its execution ownership generation."""

    window_id: int
    execution_token: UUID

    def __post_init__(self) -> None:
        """Validate window identity and execution token structure."""

        # Validate the historical window identifier.
        self._validate_window_id()

        # Validate the execution ownership token.
        self._validate_execution_token()

    def _validate_window_id(self) -> None:
        """Require a positive PostgreSQL BIGINT window identifier."""

        # Reject Boolean values and non-integer identifiers.
        if isinstance(self.window_id, bool) or not isinstance(self.window_id, int):
            raise TypeError("Window ID must be an integer")

        # Ensure the identifier fits the database storage range.
        if not 1 <= self.window_id <= _MAX_BIGINT:
            raise ValueError("Window ID must be within the positive BIGINT range")

    def _validate_execution_token(self) -> None:
        """Require a non-nil UUID execution ownership token."""

        # Require an actual UUID rather than an unvalidated string.
        if not isinstance(self.execution_token, UUID):
            raise TypeError("Execution token must be a UUID")

        # Reject the reserved all-zero UUID.
        if self.execution_token.int == 0:
            raise ValueError("Execution token must not be a nil UUID")


@dataclass(frozen=True)
class IngestionRequest:
    """Represent a standalone or orchestrated market data ingestion request."""

    market_request: MarketDataRequest
    accept_correction: bool = False
    execution_context: IngestionExecutionContext | None = None

    def __post_init__(self) -> None:
        """Validate financial input, correction policy, and execution context."""

        # Reuse the existing validated market data request contract.
        if not isinstance(self.market_request, MarketDataRequest):
            raise TypeError("Market request must be a MarketDataRequest")

        # Require explicit Boolean correction authorization.
        if not isinstance(self.accept_correction, bool):
            raise TypeError("Accept correction must be a boolean")

        # Validate optional historical execution ownership metadata.
        if self.execution_context is not None and not isinstance(
            self.execution_context,
            IngestionExecutionContext,
        ):
            raise TypeError(
                "Execution context must be an IngestionExecutionContext or None"
            )

    @property
    def is_orchestrated(self) -> bool:
        """Indicate whether the request carries historical execution context."""

        return self.execution_context is not None


@dataclass(frozen=True)
class IngestionResult:
    """Represent a confirmed terminal market data import outcome."""

    import_id: int
    series_id: int
    status: ImportStatus

    received_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    invalid_count: int = 0
    correction_count: int = 0

    last_committed_open_time: datetime | None = None
    error_message: str | None = None
    failure_code: IngestionFailureCode | None = None

    def __post_init__(self) -> None:
        """Validate import identity, counters, status and diagnostics."""

        self._validate_identifier(
            "Import ID",
            self.import_id,
        )

        self._validate_identifier(
            "Series ID",
            self.series_id,
        )

        # Normalize the status to our existing lifecycle vocabulary.
        status = ImportStatus(self.status)

        object.__setattr__(
            self,
            "status",
            status,
        )

        # Results represent confirmed terminal outcomes only.
        if status not in {
            ImportStatus.COMPLETED,
            ImportStatus.PARTIAL,
            ImportStatus.FAILED,
        }:
            raise ValueError("Ingestion result must have a terminal status")

        # Validate every counter against database storage capacity.
        for field_name in (
            "received_count",
            "inserted_count",
            "duplicate_count",
            "invalid_count",
            "correction_count",
        ):
            self._validate_counter(
                field_name,
                getattr(self, field_name),
            )

        # Ensure classified outcomes do not exceed received records.
        if self.processed_count + self.invalid_count > self.received_count:
            raise ValueError("Classified candle count exceeds received count")

        self._validate_checkpoint()
        self._validate_status_consistency()
        self._validate_failure_code()

    @staticmethod
    def _validate_identifier(
        field_name: str,
        value: int,
    ) -> None:
        """Require a positive PostgreSQL BIGINT identifier."""

        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")

        if not 1 <= value <= _MAX_BIGINT:
            raise ValueError(f"{field_name} must be within the positive BIGINT range")

    @staticmethod
    def _validate_counter(
        field_name: str,
        value: int,
    ) -> None:
        """Require a nonnegative PostgreSQL INTEGER counter."""

        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")

        if not 0 <= value <= _MAX_INTEGER:
            raise ValueError(f"{field_name} exceeds the supported counter range")

    def _validate_checkpoint(self) -> None:
        """Validate and normalize the latest committed timestamp."""

        checkpoint = self.last_committed_open_time

        # Committed processing must have a corresponding checkpoint.
        if self.processed_count > 0 and checkpoint is None:
            raise ValueError("Processed candles require a committed checkpoint")

        # No committed processing means no checkpoint should exist.
        if self.processed_count == 0 and checkpoint is not None:
            raise ValueError("Checkpoint requires at least one processed candle")

        if checkpoint is None:
            return

        if not isinstance(checkpoint, datetime):
            raise TypeError("Committed checkpoint must be a datetime")

        if checkpoint.tzinfo is None or checkpoint.utcoffset() is None:
            raise ValueError("Committed checkpoint must be timezone-aware")

        # Preserve the absolute instant using UTC representation.
        object.__setattr__(
            self,
            "last_committed_open_time",
            checkpoint.astimezone(timezone.utc),
        )

    def _validate_status_consistency(self) -> None:
        """Enforce consistent terminal statuses and diagnostic messages."""

        if self.error_message is not None:
            if not isinstance(self.error_message, str):
                raise TypeError("Error message must be a string or None")

            if not self.error_message.strip():
                raise ValueError("Error message must not be empty")

            object.__setattr__(
                self,
                "error_message",
                self.error_message.strip(),
            )

        if self.status is ImportStatus.COMPLETED:
            # A completed import must contain successfully processed data.
            if self.received_count == 0:
                raise ValueError("Completed import must contain received candles")

            # Every received candle must have a committed outcome.
            if self.processed_count != self.received_count:
                raise ValueError("Completed import must process every received candle")

            if self.invalid_count != 0:
                raise ValueError("Completed import cannot contain invalid candles")

            if self.error_message is not None:
                raise ValueError("Completed import cannot contain an error message")

        else:
            # Partial and failed imports require a diagnostic reason.
            if self.error_message is None:
                raise ValueError("Partial or failed import requires an error message")

        # An import with committed progress cannot be classified as failed.
        if self.status is ImportStatus.FAILED and self.processed_count > 0:
            raise ValueError(
                "Failed import cannot contain committed processing outcomes"
            )

    def _validate_failure_code(self) -> None:
        """Validate structured failure classification against import status."""

        failure_code = self.failure_code

        # Preserve compatibility with existing unclassified import results.
        if failure_code is None:
            return

        # Accept only enum members or their supported string representations.
        if not isinstance(failure_code, str):
            raise TypeError("Failure code must be an IngestionFailureCode or None")

        # Normalize supported strings into the existing failure enumeration.
        normalized_code = IngestionFailureCode(failure_code)

        # Structured failure codes belong only to confirmed failed imports.
        if self.status is not ImportStatus.FAILED:
            raise ValueError("Only failed imports can contain a failure code")

        # Preserve the normalized enum inside the immutable dataclass.
        object.__setattr__(
            self,
            "failure_code",
            normalized_code,
        )

    @property
    def processed_count(self) -> int:
        """Return the number of successfully committed candle outcomes."""

        return self.inserted_count + self.duplicate_count + self.correction_count

    @property
    def unprocessed_count(self) -> int:
        """Return received candles without a classified outcome."""

        return self.received_count - self.processed_count - self.invalid_count

    @property
    def is_successful(self) -> bool:
        """Indicate whether the import execution completed successfully."""

        return self.status is ImportStatus.COMPLETED

    @property
    def has_classified_failure(self) -> bool:
        """Indicate whether a confirmed failure has a structured classification."""

        return self.status is ImportStatus.FAILED and self.failure_code is not None
