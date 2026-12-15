import pytest

from app.market_data.exceptions import (
    InvalidProviderResponseError,
    MarketDataProviderError,
    NonRetryableProviderError,
    ProviderConnectionError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RetryableProviderError,
    UnsupportedProviderRequestError,
)


@pytest.mark.parametrize(
    "error_class",
    [
        ProviderTimeoutError,
        ProviderConnectionError,
        ProviderUnavailableError,
    ],
)
def test_retryable_provider_errors(
    error_class: type[MarketDataProviderError],
) -> None:
    """Verify that temporary failures inherit the retryable category."""

    error = error_class("Temporary provider failure")

    assert isinstance(error, RetryableProviderError)
    assert isinstance(error, MarketDataProviderError)
    assert not isinstance(error, NonRetryableProviderError)


@pytest.mark.parametrize(
    "error_class",
    [
        UnsupportedProviderRequestError,
        InvalidProviderResponseError,
    ],
)
def test_non_retryable_provider_errors(
    error_class: type[MarketDataProviderError],
) -> None:
    """Verify that permanent failures inherit the non-retryable category."""

    error = error_class("Non-retryable provider failure")

    assert isinstance(error, NonRetryableProviderError)
    assert isinstance(error, MarketDataProviderError)
    assert not isinstance(error, RetryableProviderError)


def test_provider_error_preserves_message() -> None:
    """Verify that custom exceptions preserve their error messages."""

    error = ProviderTimeoutError("Provider timed out")

    assert str(error) == "Provider timed out"


def test_retryable_error_can_be_caught_by_parent() -> None:
    """Catch a timeout using its parent exception category."""

    with pytest.raises(RetryableProviderError):
        raise ProviderTimeoutError("Provider timed out")


def test_non_retryable_error_can_be_caught_by_parent() -> None:
    """Catch an invalid response using its parent category."""

    with pytest.raises(NonRetryableProviderError):
        raise InvalidProviderResponseError("Malformed response")


def test_provider_exception_preserves_original_cause() -> None:
    """Verify that exception chaining preserves the underlying error."""

    original_error = TimeoutError("Underlying network timeout")

    with pytest.raises(ProviderTimeoutError) as exc_info:
        raise ProviderTimeoutError("Provider request timed out") from original_error

    assert exc_info.value.__cause__ is original_error
