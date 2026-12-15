from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Final

from app.market_data.contracts import MarketDataRequest
from app.market_data.normalization import normalize_timestamp

# Define the storage capacity of a PostgreSQL INTEGER.
# Define PostgreSQL integer storage capacities.
_MAX_INTEGER: Final[int] = 2_147_483_647
_MAX_BIGINT: Final[int] = 9_223_372_036_854_775_807

# Define the hard maximum duration of a historical request window.
_MAX_WINDOW_DURATION: Final[timedelta] = timedelta(days=7)


class HistoricalOperationStatus(StrEnum):
    """Define the overall historical ingestion operation lifecycle."""

    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class HistoricalWindowStatus(StrEnum):
    """Define the lifecycle of an individual historical ingestion window."""

    PENDING = "pending"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class HistoricalIngestionRequest:
    """Represent the configuration of a complete historical ingestion operation."""

    market_request: MarketDataRequest

    window_days: int = 7
    accept_correction: bool = False

    max_attempts_per_window: int = 3
    retry_base_delay_seconds: int = 5
    request_delay_seconds: int = 2
    retry_policy_version: int = 1

    def __post_init__(self) -> None:
        """Validate historical boundaries and execution configuration."""

        # Reuse the existing financial request contract.
        if not isinstance(self.market_request, MarketDataRequest):
            raise TypeError("Market request must be a MarketDataRequest")

        # Require explicit authorization for historical corrections.
        if not isinstance(self.accept_correction, bool):
            raise TypeError("Accept correction must be a boolean")

        # Validate the configured historical window duration.
        self._validate_integer_range(
            "Window days",
            self.window_days,
            minimum=1,
            maximum=7,
        )

        # Validate the orchestration-level attempt budget.
        self._validate_integer_range(
            "Maximum attempts per window",
            self.max_attempts_per_window,
            minimum=1,
            maximum=5,
        )

        # Validate the initial retry delay.
        self._validate_integer_range(
            "Retry base delay seconds",
            self.retry_base_delay_seconds,
            minimum=1,
            maximum=60,
        )

        # Validate the pacing delay between historical windows.
        self._validate_integer_range(
            "Request delay seconds",
            self.request_delay_seconds,
            minimum=0,
            maximum=300,
        )

        # Accept only the currently supported retry policy version.
        self._validate_integer_range(
            "Retry policy version",
            self.retry_policy_version,
            minimum=1,
            maximum=1,
        )

        # Ensure both historical boundaries align with the timeframe.
        self._validate_historical_boundaries()

    @staticmethod
    def _validate_integer_range(
        field_name: str,
        value: int,
        *,
        minimum: int,
        maximum: int,
    ) -> None:
        """Require an integer within the specified inclusive range."""

        # Reject booleans because bool is a subclass of int in Python.
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")

        # Reject values outside the supported configuration range.
        if not minimum <= value <= maximum:
            raise ValueError(f"{field_name} must be between {minimum} and {maximum}")

    def _validate_historical_boundaries(self) -> None:
        """Require historical boundaries to align with the timeframe."""

        request = self.market_request

        # Reuse existing timestamp alignment rules.
        normalize_timestamp(
            request.start_time,
            timeframe=request.timeframe,
        )

        normalize_timestamp(
            request.end_time,
            timeframe=request.timeframe,
        )


@dataclass(frozen=True)
class HistoricalWindowPlan:
    """Represent one immutable, bounded historical ingestion window."""

    window_number: int
    market_request: MarketDataRequest

    def __post_init__(self) -> None:
        """Validate window identity, duration, and historical boundaries."""

        # Validate the sequential window number.
        self._validate_window_number()

        # Require an existing validated financial request.
        if not isinstance(self.market_request, MarketDataRequest):
            raise TypeError("Market request must be a MarketDataRequest")

        # Enforce the hard maximum historical request duration.
        if self.duration > _MAX_WINDOW_DURATION:
            raise ValueError("Historical window duration cannot exceed seven days")

        # Validate both boundaries against the requested timeframe.
        self._validate_window_boundaries()

    def _validate_window_number(self) -> None:
        """Require a positive PostgreSQL INTEGER window number."""

        # Reject Boolean values and implicit integer conversions.
        if isinstance(self.window_number, bool) or not isinstance(
            self.window_number, int
        ):
            raise TypeError("Window number must be an integer")

        # Ensure the number fits the planned database column.
        if not 1 <= self.window_number <= _MAX_INTEGER:
            raise ValueError("Window number must be within the positive INTEGER range")

    def _validate_window_boundaries(self) -> None:
        """Require both request boundaries to align with the timeframe."""

        request = self.market_request

        # Reuse existing timestamp alignment validation.
        normalize_timestamp(
            request.start_time,
            timeframe=request.timeframe,
        )

        normalize_timestamp(
            request.end_time,
            timeframe=request.timeframe,
        )

    @property
    def duration(self) -> timedelta:
        """Return the duration of the planned historical window."""

        return self.market_request.end_time - self.market_request.start_time


@dataclass(frozen=True)
class HistoricalOperationProgress:
    """Represent validated execution progress across historical windows."""

    total_windows: int

    pending_windows: int = 0
    running_windows: int = 0
    retry_wait_windows: int = 0
    completed_windows: int = 0
    partial_windows: int = 0
    failed_windows: int = 0

    def __post_init__(self) -> None:
        """Validate window counts and sequential execution invariants."""

        # Require at least one planned historical window.
        self._validate_count(
            "total_windows",
            self.total_windows,
            minimum=1,
        )

        # Validate every individual lifecycle count.
        for field_name in (
            "pending_windows",
            "running_windows",
            "retry_wait_windows",
            "completed_windows",
            "partial_windows",
            "failed_windows",
        ):
            self._validate_count(
                field_name,
                getattr(self, field_name),
            )

        # Ensure every planned window belongs to exactly one status.
        if self.terminal_windows + self.remaining_windows != self.total_windows:
            raise ValueError("Window status counts must equal total windows")

        # Enforce our sequential execution policy.
        if self.running_windows + self.retry_wait_windows > 1:
            raise ValueError("Sequential ingestion allows at most one active window")

    @staticmethod
    def _validate_count(
        field_name: str,
        value: int,
        *,
        minimum: int = 0,
    ) -> None:
        """Require an integer count within PostgreSQL INTEGER capacity."""

        # Reject Boolean and non-integer values.
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")

        # Enforce the supported count range.
        if not minimum <= value <= _MAX_INTEGER:
            raise ValueError(
                f"{field_name} must be between {minimum} and {_MAX_INTEGER}"
            )

    @property
    def terminal_windows(self) -> int:
        """Return the number of windows with terminal execution outcomes."""

        return self.completed_windows + self.partial_windows + self.failed_windows

    @property
    def remaining_windows(self) -> int:
        """Return the number of windows requiring further execution."""

        return self.pending_windows + self.running_windows + self.retry_wait_windows

    @property
    def unresolved_terminal_windows(self) -> int:
        """Return terminal windows without successful completion."""

        return self.partial_windows + self.failed_windows

    @property
    def progress_percentage(self) -> float:
        """Return the percentage of windows with terminal outcomes."""

        return self.terminal_windows / self.total_windows * 100

    @property
    def success_percentage(self) -> float:
        """Return the percentage of successfully completed windows."""

        return self.completed_windows / self.total_windows * 100

    @property
    def is_finished(self) -> bool:
        """Indicate whether every planned window has a terminal outcome."""

        return self.remaining_windows == 0

    @property
    def is_successful(self) -> bool:
        """Indicate whether every planned window completed successfully."""

        return self.completed_windows == self.total_windows


@dataclass(frozen=True)
class HistoricalProcessingStatistics:
    """Represent aggregate candle-processing outcomes across import attempts."""

    received_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    invalid_count: int = 0
    correction_count: int = 0

    def __post_init__(self) -> None:
        """Validate aggregate counters and financial processing consistency."""

        # Validate every aggregate processing counter.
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

        # Ensure all classified outcomes belong to received records.
        if self.classified_count > self.received_count:
            raise ValueError("Classified candle count exceeds received count")

    @staticmethod
    def _validate_counter(
        field_name: str,
        value: int,
    ) -> None:
        """Require a nonnegative counter within PostgreSQL BIGINT capacity."""

        # Reject Boolean values and implicit numeric conversions.
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")

        # Allow aggregate counts beyond individual INTEGER capacity.
        if not 0 <= value <= _MAX_BIGINT:
            raise ValueError(f"{field_name} exceeds the supported BIGINT counter range")

    @property
    def processed_count(self) -> int:
        """Return the aggregate number of committed processing outcomes."""

        return self.inserted_count + self.duplicate_count + self.correction_count

    @property
    def classified_count(self) -> int:
        """Return all processed and rejected candle outcomes."""

        return self.processed_count + self.invalid_count

    @property
    def unprocessed_count(self) -> int:
        """Return received candles without a classified processing outcome."""

        return self.received_count - self.classified_count


@dataclass(frozen=True)
class HistoricalOperationResult:
    """Represent a confirmed outcome of historical operation execution."""

    operation_id: int
    series_id: int
    status: HistoricalOperationStatus

    progress: HistoricalOperationProgress
    statistics: HistoricalProcessingStatistics

    error_message: str | None = None

    def __post_init__(self) -> None:
        """Validate operation identity, nested contracts, and outcome."""

        # Validate persisted operation and series identifiers.
        self._validate_identifier(
            "operation_id",
            self.operation_id,
        )

        self._validate_identifier(
            "series_id",
            self.series_id,
        )

        # Normalize supported status strings into lifecycle enums.
        status = HistoricalOperationStatus(self.status)

        object.__setattr__(
            self,
            "status",
            status,
        )

        # Require validated nested contracts.
        if not isinstance(
            self.progress,
            HistoricalOperationProgress,
        ):
            raise TypeError("Progress must be a HistoricalOperationProgress")

        if not isinstance(
            self.statistics,
            HistoricalProcessingStatistics,
        ):
            raise TypeError("Statistics must be a HistoricalProcessingStatistics")

        # Validate diagnostic information and lifecycle consistency.
        self._validate_error_message()
        self._validate_status_consistency()
        self._validate_processing_consistency()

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

    def _validate_error_message(self) -> None:
        """Validate and normalize optional diagnostic information."""

        if self.error_message is None:
            return

        if not isinstance(self.error_message, str):
            raise TypeError("Error message must be a string or None")

        if not self.error_message.strip():
            raise ValueError("Error message must not be empty")

        object.__setattr__(
            self,
            "error_message",
            self.error_message.strip(),
        )

    def _validate_status_consistency(self) -> None:
        """Enforce consistency between operation status and window outcomes."""

        # Results represent stopped execution sessions.
        if self.status in {
            HistoricalOperationStatus.PENDING,
            HistoricalOperationStatus.RUNNING,
        }:
            raise ValueError("Operation result must represent stopped execution")

        # A stopped execution must not contain an active import window.
        if self.progress.running_windows != 0:
            raise ValueError("Stopped operation cannot contain running windows")

        # Terminal operations cannot have scheduled window retries.
        if self.is_terminal and self.progress.retry_wait_windows != 0:
            raise ValueError("Terminal operation cannot contain retry-wait windows")

        if self.status is HistoricalOperationStatus.COMPLETED:
            # Successful completion requires every window to succeed.
            if not self.progress.is_successful:
                raise ValueError("Completed operation requires all windows to complete")

            if self.error_message is not None:
                raise ValueError("Completed operation cannot contain an error message")

            return

        # Every unsuccessful or paused outcome requires a diagnostic.
        if self.error_message is None:
            raise ValueError("Non-completed operation requires an error message")

        if self.status is HistoricalOperationStatus.PARTIAL:
            # Partial operations must have resolved every window.
            if not self.progress.is_finished:
                raise ValueError(
                    "Partial operation requires all windows to be terminal"
                )

            if self.progress.is_successful:
                raise ValueError("Partial operation requires unsuccessful windows")

            # No completed windows and at least one failure means failure.
            if (
                self.progress.completed_windows == 0
                and self.progress.failed_windows > 0
            ):
                raise ValueError(
                    "Operation without completed windows and with failures "
                    "must be classified as failed"
                )

        elif self.status is HistoricalOperationStatus.FAILED:
            # A failed operation cannot contain only successful windows.
            if self.progress.is_successful:
                raise ValueError("Failed operation cannot have all windows completed")

            # Fully resolved window outcomes must follow the aggregation rule.
            if self.progress.is_finished and (
                self.progress.completed_windows > 0 or self.progress.failed_windows == 0
            ):
                raise ValueError(
                    "Resolved operation outcomes must be classified as partial"
                )

        elif self.status is HistoricalOperationStatus.PAUSED:
            # A paused operation must have remaining work to resume.
            if self.progress.is_finished:
                raise ValueError("Paused operation requires remaining windows")

    def _validate_processing_consistency(self) -> None:
        """Enforce minimum consistency between windows and candle outcomes."""

        # Each completed window must have processed at least one candle.
        if self.statistics.processed_count < self.progress.completed_windows:
            raise ValueError(
                "Processed candle count cannot be less than completed windows"
            )

    @property
    def is_terminal(self) -> bool:
        """Indicate whether the historical operation has a terminal status."""

        return self.status in {
            HistoricalOperationStatus.COMPLETED,
            HistoricalOperationStatus.PARTIAL,
            HistoricalOperationStatus.FAILED,
        }

    @property
    def is_successful(self) -> bool:
        """Indicate whether the historical operation completed successfully."""

        return self.status is HistoricalOperationStatus.COMPLETED

    @property
    def can_resume(self) -> bool:
        """Indicate whether the operation lifecycle permits resumption."""

        return self.status is HistoricalOperationStatus.PAUSED
