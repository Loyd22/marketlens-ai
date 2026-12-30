"""Unit tests para sa economic retry at failure policies."""

import pytest

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicProviderAuthenticationError,
    EconomicProviderConnectionError,
    EconomicProviderRateLimitedError,
    EconomicProviderTimeoutError,
    EconomicProviderUnavailableError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.failure_policy import (
    EconomicFailurePolicy,
)


@pytest.mark.parametrize(
    ("attempt_number", "expected_delay"),
    [
        (1, 30),
        (2, 120),
    ],
)
def test_timeout_retry_delay(
    attempt_number: int,
    expected_delay: int,
) -> None:
    """Tiyaking bounded at tama ang timeout retry delay."""

    decision = EconomicFailurePolicy().classify(
        EconomicProviderTimeoutError("timeout"),
        attempt_number=attempt_number,
        max_attempts=3,
    )

    assert decision.action == "retry"

    assert decision.retry_delay_seconds == expected_delay


def test_retry_exhaustion() -> None:
    """Hindi na dapat mag-retry pagkatapos ng maximum attempts."""

    decision = EconomicFailurePolicy().classify(
        EconomicProviderTimeoutError("timeout"),
        attempt_number=3,
        max_attempts=3,
    )

    assert decision.action == "fail"
    assert decision.retry_delay_seconds is None


@pytest.mark.parametrize(
    "error",
    [
        EconomicProviderConnectionError("connection error"),
        EconomicProviderUnavailableError("unavailable"),
    ],
)
def test_retry_temporary_provider_failure(
    error: Exception,
) -> None:
    """Retryable ang temporary provider failures."""

    decision = EconomicFailurePolicy().classify(
        error,
        attempt_number=1,
        max_attempts=3,
    )

    assert decision.action == "retry"
    assert decision.retry_delay_seconds == 30


def test_suspend_access_denied_provider() -> None:
    """I-suspend ang provider na nag-deny ng access."""

    decision = EconomicFailurePolicy().classify(
        EconomicProviderAuthenticationError("forbidden"),
        attempt_number=1,
        max_attempts=3,
    )

    assert decision.action == "suspend"
    assert decision.failure_code == "provider_access_denied"
    assert decision.retry_delay_seconds is None


@pytest.mark.parametrize(
    "retry_after",
    [None, 0, 60, 3600, 86400],
)
def test_suspend_rate_limited_provider(
    retry_after: int | None,
) -> None:
    """Hindi dapat mag-auto-retry kapag rate limited."""

    decision = EconomicFailurePolicy().classify(
        EconomicProviderRateLimitedError(
            "rate limited",
            retry_after_seconds=retry_after,
        ),
        attempt_number=1,
        max_attempts=3,
    )

    assert decision.action == "suspend"
    assert decision.failure_code == "provider_rate_limited"
    assert decision.retry_delay_seconds is None


def test_suspend_provider_with_explicit_cooldown() -> None:
    """Igalang ang provider-wide Retry-After requirement."""

    decision = EconomicFailurePolicy().classify(
        EconomicProviderUnavailableError(
            "temporarily unavailable",
            retry_after_seconds=180,
        ),
        attempt_number=1,
        max_attempts=3,
    )

    assert decision.action == "suspend"

    assert decision.failure_code == "provider_cooldown_required"

    assert "180 seconds" in decision.error_message


@pytest.mark.parametrize(
    "error",
    [
        InvalidEconomicProviderResponseError("invalid response"),
        UnsupportedEconomicProviderRequestError("unsupported"),
        EconomicDataConflictError("conflicting content"),
        InvalidEconomicContractError("invalid contract"),
        RuntimeError("unexpected internal failure"),
    ],
)
def test_non_retryable_errors(
    error: Exception,
) -> None:
    """Hindi awtomatikong nire-retry ang permanent failures."""

    decision = EconomicFailurePolicy().classify(
        error,
        attempt_number=1,
        max_attempts=3,
    )

    assert decision.action == "fail"
    assert decision.retry_delay_seconds is None


def test_ownership_loss_is_propagated() -> None:
    """Agad na ihinto ang execution kapag nawala ang ownership."""

    with pytest.raises(EconomicRefreshOwnershipError):
        EconomicFailurePolicy().classify(
            EconomicRefreshOwnershipError("lease lost"),
            attempt_number=1,
            max_attempts=3,
        )


@pytest.mark.parametrize(
    ("attempt_number", "max_attempts"),
    [
        (0, 3),
        (4, 3),
        (1, 4),
        (True, 3),
        (1, 0),
    ],
)
def test_reject_invalid_attempt_configuration(
    attempt_number: int,
    max_attempts: int,
) -> None:
    """Pigilan ang invalid o unbounded retry configurations."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicFailurePolicy().classify(
            EconomicProviderTimeoutError("timeout"),
            attempt_number=attempt_number,
            max_attempts=max_attempts,
        )


def test_error_message_does_not_expose_raw_exception() -> None:
    """Hindi dapat mailantad ang sensitive raw exception details."""

    decision = EconomicFailurePolicy().classify(
        RuntimeError("secret-token-example"),
        attempt_number=1,
        max_attempts=3,
    )

    assert "secret-token-example" not in (decision.error_message)

    assert decision.failure_code == ("internal_ingestion_error")
