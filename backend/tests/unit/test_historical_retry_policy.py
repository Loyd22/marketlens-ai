import pytest

from app.market_data.historical_retry_policy import (
    HistoricalRetryAction,
    HistoricalRetryDecision,
    HistoricalRetryPolicy,
)
from app.market_data.ingestion_contracts import (
    IngestionFailureCode,
)


@pytest.mark.parametrize(
    ("failure_code", "expected_action"),
    [
        (
            IngestionFailureCode.PROVIDER_TIMEOUT,
            HistoricalRetryAction.RETRY,
        ),
        (
            IngestionFailureCode.PROVIDER_CONNECTION,
            HistoricalRetryAction.RETRY,
        ),
        (
            IngestionFailureCode.PROVIDER_UNAVAILABLE,
            HistoricalRetryAction.RETRY,
        ),
        (
            IngestionFailureCode.PROVIDER_RATE_LIMITED,
            HistoricalRetryAction.SUSPEND,
        ),
        (
            IngestionFailureCode.UNSUPPORTED_REQUEST,
            HistoricalRetryAction.FATAL,
        ),
        (
            IngestionFailureCode.INVALID_PROVIDER_RESPONSE,
            HistoricalRetryAction.FATAL,
        ),
        (
            IngestionFailureCode.NORMALIZATION_FAILED,
            HistoricalRetryAction.FATAL,
        ),
        (
            IngestionFailureCode.CORRECTION_REQUIRED,
            HistoricalRetryAction.FATAL,
        ),
        (
            IngestionFailureCode.PROVIDER_ERROR,
            HistoricalRetryAction.SUSPEND,
        ),
        (
            IngestionFailureCode.PERSISTENCE_FAILED,
            HistoricalRetryAction.SUSPEND,
        ),
        (
            IngestionFailureCode.EXECUTION_ABANDONED,
            HistoricalRetryAction.SUSPEND,
        ),
        (
            None,
            HistoricalRetryAction.SUSPEND,
        ),
    ],
)
def test_retry_policy_classifies_failures(
    failure_code: IngestionFailureCode | None,
    expected_action: HistoricalRetryAction,
) -> None:
    """Classify every supported failure code explicitly."""

    decision = HistoricalRetryPolicy.evaluate(
        failure_code=failure_code,
        attempt_number=1,
        max_attempts=3,
        base_delay_seconds=5,
        jitter_sample=0,
    )

    assert decision.action is expected_action

    if expected_action is HistoricalRetryAction.RETRY:
        assert decision.delay_seconds == 5

    else:
        assert decision.delay_seconds is None


@pytest.mark.parametrize(
    ("attempt_number", "max_attempts"),
    [
        (1, 1),
        (2, 2),
        (3, 3),
        (4, 4),
        (5, 5),
    ],
)
def test_retry_policy_enforces_attempt_budget(
    attempt_number: int,
    max_attempts: int,
) -> None:
    """Prevent retry attempts beyond the configured budget."""

    decision = HistoricalRetryPolicy.evaluate(
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
        attempt_number=attempt_number,
        max_attempts=max_attempts,
        base_delay_seconds=5,
        jitter_sample=0,
    )

    assert decision.action is HistoricalRetryAction.EXHAUSTED
    assert decision.delay_seconds is None


@pytest.mark.parametrize(
    ("attempt_number", "base_delay", "sample", "expected_delay"),
    [
        (1, 5, 0, 5),
        (2, 5, 0, 10),
        (3, 5, 0, 20),
        (4, 5, 0, 40),
        (1, 5, 0.5, 5.625),
        (1, 5, 1, 6.25),
        (2, 5, 1, 12.5),
        (1, 60, 0, 60),
        (2, 60, 0, 60),
        (3, 60, 1, 75),
        (4, 60, 1, 75),
    ],
)
def test_retry_policy_calculates_backoff(
    attempt_number: int,
    base_delay: int,
    sample: float,
    expected_delay: float,
) -> None:
    """Calculate exponential backoff, jitter and maximum delay."""

    decision = HistoricalRetryPolicy.evaluate(
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
        attempt_number=attempt_number,
        max_attempts=5,
        base_delay_seconds=base_delay,
        jitter_sample=sample,
    )

    assert decision.action is HistoricalRetryAction.RETRY

    assert decision.delay_seconds == pytest.approx(expected_delay)


@pytest.mark.parametrize(
    ("failure_code", "expected_action"),
    [
        (
            IngestionFailureCode.CORRECTION_REQUIRED,
            HistoricalRetryAction.FATAL,
        ),
        (
            IngestionFailureCode.PERSISTENCE_FAILED,
            HistoricalRetryAction.SUSPEND,
        ),
        (
            IngestionFailureCode.PROVIDER_RATE_LIMITED,
            HistoricalRetryAction.SUSPEND,
        ),
    ],
)
def test_retry_policy_classification_precedes_budget(
    failure_code: IngestionFailureCode,
    expected_action: HistoricalRetryAction,
) -> None:
    """Preserve fatal and suspension decisions on the final attempt."""

    decision = HistoricalRetryPolicy.evaluate(
        failure_code=failure_code,
        attempt_number=3,
        max_attempts=3,
        base_delay_seconds=5,
        jitter_sample=0,
    )

    assert decision.action is expected_action
    assert decision.delay_seconds is None


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("attempt_number", 0),
        ("attempt_number", 4),
        ("max_attempts", 0),
        ("max_attempts", 6),
        ("base_delay_seconds", 0),
        ("base_delay_seconds", 61),
        ("policy_version", 0),
        ("policy_version", 2),
        ("jitter_sample", -0.1),
        ("jitter_sample", 1.1),
        ("jitter_sample", float("nan")),
        ("jitter_sample", float("inf")),
        ("jitter_sample", float("-inf")),
    ],
)
def test_retry_policy_rejects_invalid_values(
    field_name: str,
    value: int | float,
) -> None:
    """Reject invalid configuration values and nonfinite jitter."""

    configuration = {
        "failure_code": IngestionFailureCode.PROVIDER_TIMEOUT,
        "attempt_number": 1,
        "max_attempts": 3,
        "base_delay_seconds": 5,
        "jitter_sample": 0,
        "policy_version": 1,
    }

    configuration[field_name] = value

    with pytest.raises(ValueError):
        HistoricalRetryPolicy.evaluate(**configuration)


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("attempt_number", True),
        ("attempt_number", 1.5),
        ("max_attempts", True),
        ("max_attempts", "3"),
        ("base_delay_seconds", False),
        ("base_delay_seconds", 5.5),
        ("policy_version", True),
        ("jitter_sample", True),
        ("jitter_sample", "0.5"),
        ("failure_code", "provider_timeout"),
    ],
)
def test_retry_policy_rejects_invalid_types(
    field_name: str,
    value: object,
) -> None:
    """Reject implicit conversions and invalid input types."""

    configuration = {
        "failure_code": IngestionFailureCode.PROVIDER_TIMEOUT,
        "attempt_number": 1,
        "max_attempts": 3,
        "base_delay_seconds": 5,
        "jitter_sample": 0,
        "policy_version": 1,
    }

    configuration[field_name] = value

    with pytest.raises(TypeError):
        HistoricalRetryPolicy.evaluate(**configuration)


@pytest.mark.parametrize(
    "delay",
    [
        None,
        0,
        -1,
        76,
        float("nan"),
        float("inf"),
        True,
    ],
)
def test_retry_decision_requires_valid_delay(
    delay: float | None,
) -> None:
    """Prevent retry decisions without a valid backoff delay."""

    with pytest.raises(ValueError):
        HistoricalRetryDecision(
            action=HistoricalRetryAction.RETRY,
            delay_seconds=delay,
        )


@pytest.mark.parametrize(
    "action",
    [
        HistoricalRetryAction.EXHAUSTED,
        HistoricalRetryAction.FATAL,
        HistoricalRetryAction.SUSPEND,
    ],
)
def test_non_retry_decision_rejects_delay(
    action: HistoricalRetryAction,
) -> None:
    """Ensure non-retry actions cannot carry a retry schedule."""

    with pytest.raises(ValueError):
        HistoricalRetryDecision(
            action=action,
            delay_seconds=5,
        )


def test_abandoned_attempt_remains_suspended_in_normal_execution() -> None:
    """Prevent ordinary execution from retrying abandoned attempts."""

    decision = HistoricalRetryPolicy.evaluate(
        failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
        attempt_number=1,
        max_attempts=3,
        base_delay_seconds=5,
        jitter_sample=0.0,
    )

    assert decision.action is HistoricalRetryAction.SUSPEND
    assert decision.delay_seconds is None


@pytest.mark.parametrize(
    ("attempt_number", "expected_delay"),
    [
        (1, 5.0),
        (2, 10.0),
        (3, 20.0),
        (4, 40.0),
    ],
)
def test_recovery_retries_abandoned_attempt(
    attempt_number: int,
    expected_delay: float,
) -> None:
    """Allow reconciled abandoned attempts to retry within their budget."""

    decision = HistoricalRetryPolicy.evaluate_recovery(
        failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
        attempt_number=attempt_number,
        max_attempts=5,
        base_delay_seconds=5,
        jitter_sample=0.0,
    )

    assert decision.action is HistoricalRetryAction.RETRY
    assert decision.delay_seconds == expected_delay


@pytest.mark.parametrize(
    "max_attempts",
    [1, 2, 3, 4, 5],
)
def test_recovery_exhausts_abandoned_attempt_budget(
    max_attempts: int,
) -> None:
    """Prevent recovery from resetting the persisted attempt budget."""

    decision = HistoricalRetryPolicy.evaluate_recovery(
        failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
        attempt_number=max_attempts,
        max_attempts=max_attempts,
        base_delay_seconds=5,
        jitter_sample=0.0,
    )

    assert decision.action is HistoricalRetryAction.EXHAUSTED
    assert decision.delay_seconds is None


@pytest.mark.parametrize(
    "failure_code",
    [
        code
        for code in IngestionFailureCode
        if code is not IngestionFailureCode.EXECUTION_ABANDONED
    ]
    + [None],
)
def test_recovery_preserves_normal_failure_policy(
    failure_code: IngestionFailureCode | None,
) -> None:
    """Preserve normal policy decisions for non-abandoned failures."""

    normal = HistoricalRetryPolicy.evaluate(
        failure_code=failure_code,
        attempt_number=1,
        max_attempts=3,
        base_delay_seconds=5,
        jitter_sample=0.5,
    )

    recovery = HistoricalRetryPolicy.evaluate_recovery(
        failure_code=failure_code,
        attempt_number=1,
        max_attempts=3,
        base_delay_seconds=5,
        jitter_sample=0.5,
    )

    assert recovery == normal


def test_recovery_backoff_respects_maximum_delay() -> None:
    """Apply the shared capped backoff calculation during recovery."""

    decision = HistoricalRetryPolicy.evaluate_recovery(
        failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
        attempt_number=4,
        max_attempts=5,
        base_delay_seconds=60,
        jitter_sample=1.0,
    )

    assert decision.action is HistoricalRetryAction.RETRY
    assert decision.delay_seconds == 75.0


def test_recovery_rejects_invalid_attempt_budget() -> None:
    """Reject inconsistent attempt numbering during recovery."""

    with pytest.raises(ValueError):
        HistoricalRetryPolicy.evaluate_recovery(
            failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
            attempt_number=4,
            max_attempts=3,
            base_delay_seconds=5,
            jitter_sample=0.0,
        )
