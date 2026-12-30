"""Public API contracts for economic refresh operations."""

from datetime import timedelta
from typing import Literal, Self

from pydantic import (
    Field,
    computed_field,
    model_validator,
)

from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.schemas.economic_context_query import (
    DatabaseId,
    EconomicRequestSchema,
    EconomicResponseSchema,
    ProviderCode,
    UtcTimestamp,
)

MAX_REFRESH_DURATION = timedelta(days=366)


EconomicRefreshStatus = Literal[
    "pending",
    "running",
    "retry_wait",
    "completed",
    "partial",
    "failed",
]


EconomicAttemptStatus = Literal[
    "running",
    "completed",
    "partial",
    "failed",
]


# ============================================================
# Refresh registration
# ============================================================


class EconomicRefreshRequest(EconomicRequestSchema):
    """Nagva-validate ng economic refresh request."""

    requested_start: UtcTimestamp

    requested_end: UtcTimestamp

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        """Tiyaking valid at bounded ang refresh interval."""

        if self.requested_start >= self.requested_end:
            raise ValueError("requested_start must be earlier than requested_end.")

        if self.requested_end - self.requested_start > MAX_REFRESH_DURATION:
            raise ValueError("Economic refresh cannot exceed 366 days.")

        return self


class EconomicRefreshRegisteredResponse(EconomicResponseSchema):
    """Naglalaman ng resulta ng refresh registration."""

    operation_id: DatabaseId

    created: bool

    status: EconomicRefreshStatus

    unit_ids: list[DatabaseId] = Field(
        min_length=1,
    )


# ============================================================
# Import accounting
# ============================================================


class EconomicImportCountsResponse(EconomicResponseSchema):
    """Naglalaman ng classified import outcomes."""

    received_count: int = Field(ge=0)

    inserted_count: int = Field(ge=0)

    duplicate_count: int = Field(ge=0)

    revision_count: int = Field(ge=0)

    rejected_count: int = Field(ge=0)

    conflict_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_accounting(self) -> Self:
        """Tiyaking accounted ang lahat ng received records."""

        classified = (
            self.inserted_count
            + self.duplicate_count
            + self.revision_count
            + self.rejected_count
            + self.conflict_count
        )

        if self.received_count != classified:
            raise ValueError("Economic import accounting mismatch.")

        return self

    @computed_field
    @property
    def persisted_count(self) -> int:
        """Kunin ang bilang ng bagong persisted records."""

        return self.inserted_count + self.revision_count


# ============================================================
# Import attempt and unit responses
# ============================================================


class EconomicImportAttemptResponse(EconomicResponseSchema):
    """Naglalaman ng public import attempt information."""

    attempt_id: DatabaseId

    attempt_number: int = Field(ge=1)

    status: EconomicAttemptStatus

    started_at: UtcTimestamp

    completed_at: UtcTimestamp | None = None

    counts: EconomicImportCountsResponse

    failure_code: str | None = Field(
        default=None,
        max_length=50,
    )

    message: str | None = None

    has_diagnostic: bool


class EconomicRefreshUnitResponse(EconomicResponseSchema):
    """Naglalaman ng status at attempts ng refresh unit."""

    unit_id: DatabaseId

    provider_code: ProviderCode

    capability: EconomicProviderCapability

    requested_start: UtcTimestamp

    requested_end: UtcTimestamp

    status: EconomicRefreshStatus

    max_attempts: int = Field(
        ge=1,
        le=3,
    )

    next_retry_at: UtcTimestamp | None = None

    attempts: list[EconomicImportAttemptResponse] = Field(
        max_length=3,
    )

    @model_validator(mode="after")
    def validate_retry_schedule(self) -> Self:
        """Tiyaking consistent ang persisted retry schedule."""

        if self.status == "retry_wait":
            if self.next_retry_at is None:
                raise ValueError("Retry wait requires next_retry_at.")

        elif self.next_retry_at is not None:
            raise ValueError("Only retry-wait units may have a retry schedule.")

        if len(self.attempts) > self.max_attempts:
            raise ValueError("Attempt count exceeds the retry budget.")

        return self


# ============================================================
# Operation progress
# ============================================================


class EconomicRefreshProgressResponse(EconomicResponseSchema):
    """Naglalaman ng classified refresh unit progress."""

    total: int = Field(ge=1)

    pending: int = Field(ge=0)

    running: int = Field(ge=0)

    retry_wait: int = Field(ge=0)

    completed: int = Field(ge=0)

    partial: int = Field(ge=0)

    failed: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_progress(self) -> Self:
        """Tiyaking accounted ang lahat ng refresh units."""

        classified = (
            self.pending
            + self.running
            + self.retry_wait
            + self.completed
            + self.partial
            + self.failed
        )

        if classified != self.total:
            raise ValueError("Economic refresh progress mismatch.")

        return self

    @computed_field
    @property
    def finished(self) -> int:
        """Kunin ang bilang ng terminal refresh units."""

        return self.completed + self.partial + self.failed

    @computed_field
    @property
    def remaining(self) -> int:
        """Kunin ang bilang ng unfinished refresh units."""

        return self.total - self.finished

    @computed_field
    @property
    def progress_percentage(self) -> float:
        """Kalkulahin ang terminal unit completion percentage."""

        return round(
            self.finished / self.total * 100,
            2,
        )


class EconomicRefreshStatusResponse(EconomicResponseSchema):
    """Naglalaman ng buong public refresh operation snapshot."""

    operation_id: DatabaseId

    snapshot_at: UtcTimestamp

    status: EconomicRefreshStatus

    requested_start: UtcTimestamp

    requested_end: UtcTimestamp

    created_at: UtcTimestamp

    started_at: UtcTimestamp | None = None

    completed_at: UtcTimestamp | None = None

    progress: EconomicRefreshProgressResponse

    counts: EconomicImportCountsResponse

    units: list[EconomicRefreshUnitResponse] = Field(
        min_length=1,
    )
