from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Final

from app.market_data.ingestion_contracts import (
    IngestionFailureCode,
)

# Define retry policy version 1 configuration.
_POLICY_VERSION: Final[int] = 1
_MAX_BASE_DELAY_SECONDS: Final[int] = 60
_MAX_JITTER_RATIO: Final[float] = 0.25


# Only explicitly approved failures are automatically retried.
_RETRYABLE_FAILURE_CODES = frozenset(
    {
        IngestionFailureCode.PROVIDER_TIMEOUT,
        IngestionFailureCode.PROVIDER_CONNECTION,
        IngestionFailureCode.PROVIDER_UNAVAILABLE,
    }
)


# Fatal failures require correction or investigation.
_FATAL_FAILURE_CODES = frozenset(
    {
        IngestionFailureCode.UNSUPPORTED_REQUEST,
        IngestionFailureCode.INVALID_PROVIDER_RESPONSE,
        IngestionFailureCode.NORMALIZATION_FAILED,
        IngestionFailureCode.CORRECTION_REQUIRED,
    }
)


class HistoricalRetryAction(StrEnum):
    """Define the decisions available after a historical import failure."""

    RETRY = "retry"
    EXHAUSTED = "exhausted"
    FATAL = "fatal"
    SUSPEND = "suspend"


@dataclass(frozen=True)
class HistoricalRetryDecision:
    """Represent an immutable decision produced by the retry policy."""

    action: HistoricalRetryAction
    delay_seconds: float | None = None

    def __post_init__(self) -> None:
        """Validate the relationship between the action and retry delay."""

        action = HistoricalRetryAction(self.action)

        object.__setattr__(
            self,
            "action",
            action,
        )

        if action is HistoricalRetryAction.RETRY:
            delay = self.delay_seconds

            # Only retry decisions may carry a positive finite delay.
            if (
                isinstance(delay, bool)
                or not isinstance(delay, (int, float))
                or not isfinite(delay)
                or not 0 < delay <= 75
            ):
                raise ValueError(
                    "Retry decision requires a delay between 0 and 75 seconds"
                )

        elif self.delay_seconds is not None:
            raise ValueError("Non-retry decisions cannot contain a retry delay")


class HistoricalRetryPolicy:
    """Evaluate historical failures using a versioned retry policy."""

    @staticmethod
    def evaluate(
        *,
        failure_code: IngestionFailureCode | None,
        attempt_number: int,
        max_attempts: int,
        base_delay_seconds: int,
        jitter_sample: float,
        policy_version: int = _POLICY_VERSION,
    ) -> HistoricalRetryDecision:
        """Classify a failed attempt and calculate its next action."""

        # Validate durable attempt and policy configuration.
        HistoricalRetryPolicy._validate_configuration(
            attempt_number=attempt_number,
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
            jitter_sample=jitter_sample,
            policy_version=policy_version,
        )

        # Require a structured failure code when one is provided.
        if failure_code is not None and not isinstance(
            failure_code,
            IngestionFailureCode,
        ):
            raise TypeError("Failure code must be an IngestionFailureCode or None")

        # Fatal failures must never be automatically retried.
        if failure_code in _FATAL_FAILURE_CODES:
            return HistoricalRetryDecision(
                action=HistoricalRetryAction.FATAL,
            )

        # Suspend unknown, rate-limited, persistence and abandoned failures.
        if failure_code not in _RETRYABLE_FAILURE_CODES:
            return HistoricalRetryDecision(
                action=HistoricalRetryAction.SUSPEND,
            )

        # The first request counts toward the total attempt budget.
        if attempt_number >= max_attempts:
            return HistoricalRetryDecision(
                action=HistoricalRetryAction.EXHAUSTED,
            )

        # Calculate the shared exponential backoff.
        delay = HistoricalRetryPolicy._calculate_backoff(
            attempt_number=attempt_number,
            base_delay_seconds=base_delay_seconds,
            jitter_sample=jitter_sample,
        )

        return HistoricalRetryDecision(
            action=HistoricalRetryAction.RETRY,
            delay_seconds=delay,
        )

    @staticmethod
    def evaluate_recovery(
        *,
        failure_code: IngestionFailureCode | None,
        attempt_number: int,
        max_attempts: int,
        base_delay_seconds: int,
        jitter_sample: float,
        policy_version: int = _POLICY_VERSION,
    ) -> HistoricalRetryDecision:
        """Evaluate a reconciled failure during authorized crash recovery."""

        # Reuse normal policy validation and failure classifications.
        decision = HistoricalRetryPolicy.evaluate(
            failure_code=failure_code,
            attempt_number=attempt_number,
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
            jitter_sample=jitter_sample,
            policy_version=policy_version,
        )

        if failure_code is not IngestionFailureCode.EXECUTION_ABANDONED:
            return decision

        # Abandoned attempts consume the persisted attempt budget.
        if attempt_number >= max_attempts:
            return HistoricalRetryDecision(
                action=HistoricalRetryAction.EXHAUSTED,
            )

        # Reuse the shared backoff calculation.
        delay = HistoricalRetryPolicy._calculate_backoff(
            attempt_number=attempt_number,
            base_delay_seconds=base_delay_seconds,
            jitter_sample=jitter_sample,
        )

        return HistoricalRetryDecision(
            action=HistoricalRetryAction.RETRY,
            delay_seconds=delay,
        )

    @staticmethod
    def _calculate_backoff(
        *,
        attempt_number: int,
        base_delay_seconds: int,
        jitter_sample: float,
    ) -> float:
        """Calculate bounded exponential backoff with jitter."""

        # Cap the base exponential delay.
        base_backoff = min(
            _MAX_BASE_DELAY_SECONDS,
            base_delay_seconds * (2 ** (attempt_number - 1)),
        )

        # Apply the configured jitter ratio.
        jitter = base_backoff * _MAX_JITTER_RATIO * jitter_sample

        return float(base_backoff + jitter)

    @staticmethod
    def _validate_configuration(
        *,
        attempt_number: int,
        max_attempts: int,
        base_delay_seconds: int,
        jitter_sample: float,
        policy_version: int,
    ) -> None:
        """Validate retry inputs before applying policy rules."""

        # Reject booleans and implicit integer conversions.
        for name, value in (
            ("attempt_number", attempt_number),
            ("max_attempts", max_attempts),
            ("base_delay_seconds", base_delay_seconds),
            ("policy_version", policy_version),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer")

        if policy_version != _POLICY_VERSION:
            raise ValueError("Unsupported historical retry policy version")

        if not 1 <= max_attempts <= 5:
            raise ValueError("Maximum attempts must be between 1 and 5")

        if not 1 <= attempt_number <= max_attempts:
            raise ValueError("Attempt number exceeds the valid attempt budget")

        if not 1 <= base_delay_seconds <= 60:
            raise ValueError("Base delay must be between 1 and 60 seconds")

        # Require a finite jitter sample within the unit interval.
        if isinstance(jitter_sample, bool) or not isinstance(
            jitter_sample, (int, float)
        ):
            raise TypeError("Jitter sample must be numeric")

        if not isfinite(jitter_sample) or not 0 <= jitter_sample <= 1:
            raise ValueError("Jitter sample must be between 0 and 1")
