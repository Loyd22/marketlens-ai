"""Public read-only API contracts for historical ingestion progress."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.repositories.historical_ingestion_progress_repository import (
    HistoricalOperationSnapshot,
)


class HistoricalWindowProgressResponse(BaseModel):
    """Describe the persisted lifecycle of ingestion windows."""

    model_config = ConfigDict(extra="forbid")

    total: int = Field(ge=1)
    pending: int = Field(ge=0)
    running: int = Field(ge=0)
    retry_wait: int = Field(ge=0)
    completed: int = Field(ge=0)
    partial: int = Field(ge=0)
    failed: int = Field(ge=0)
    remaining: int = Field(ge=0)
    progress_percentage: float = Field(ge=0, le=100)


class HistoricalProcessingResponse(BaseModel):
    """Describe persisted financial candle-processing counts."""

    model_config = ConfigDict(extra="forbid")

    received: int = Field(ge=0)
    inserted: int = Field(ge=0)
    duplicate: int = Field(ge=0)
    corrected: int = Field(ge=0)
    invalid: int = Field(ge=0)
    processed: int = Field(ge=0)
    unprocessed: int = Field(ge=0)


class HistoricalOperationStatusResponse(BaseModel):
    """Return a safe status representation for dashboard polling."""

    model_config = ConfigDict(extra="forbid")

    operation_id: int = Field(gt=0)
    series_id: int = Field(gt=0)
    status: Literal[
        "pending",
        "running",
        "paused",
        "completed",
        "partial",
        "failed",
    ]
    progress: HistoricalWindowProgressResponse
    statistics: HistoricalProcessingResponse
    has_diagnostic: bool

    @classmethod
    def from_snapshot(
        cls,
        snapshot: HistoricalOperationSnapshot,
    ) -> "HistoricalOperationStatusResponse":
        """Convert the existing persisted snapshot into an API response."""

        progress = snapshot.progress
        statistics = snapshot.statistics

        return cls(
            operation_id=snapshot.operation_id,
            series_id=snapshot.series_id,
            status=snapshot.status.value,
            progress=HistoricalWindowProgressResponse(
                total=progress.total_windows,
                pending=progress.pending_windows,
                running=progress.running_windows,
                retry_wait=progress.retry_wait_windows,
                completed=progress.completed_windows,
                partial=progress.partial_windows,
                failed=progress.failed_windows,
                remaining=progress.remaining_windows,
                progress_percentage=progress.progress_percentage,
            ),
            statistics=HistoricalProcessingResponse(
                received=statistics.received_count,
                inserted=statistics.inserted_count,
                duplicate=statistics.duplicate_count,
                corrected=statistics.correction_count,
                invalid=statistics.invalid_count,
                processed=statistics.processed_count,
                unprocessed=statistics.unprocessed_count,
            ),
            # Do not return raw provider/database diagnostics to the UI.
            has_diagnostic=snapshot.error_message is not None,
        )
