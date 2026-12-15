import pytest
import requests

from app.market_data.adapters.dukascopy import (
    _translate_http_error,
)
from app.market_data.exceptions import (
    NonRetryableProviderError,
    ProviderRateLimitedError,
    ProviderUnavailableError,
)
from app.market_data.ingestion_contracts import (
    IngestionFailureCode,
)
from app.services.market_data_ingestion_service import (
    MarketDataIngestionService,
)


def test_http_429_is_classified_as_rate_limited() -> None:
    """Distinguish HTTP rate limiting from ordinary service failures."""

    response = requests.Response()
    response.status_code = 429

    error = requests.exceptions.HTTPError(
        "Too Many Requests",
        response=response,
    )

    translated = _translate_http_error(error)

    assert type(translated) is ProviderRateLimitedError

    # Preserve compatibility with existing provider error handlers.
    assert isinstance(
        translated,
        ProviderUnavailableError,
    )


@pytest.mark.parametrize(
    "status_code",
    [500, 502, 503, 504],
)
def test_temporary_service_errors_remain_unavailable(
    status_code: int,
) -> None:
    """Preserve existing classification for temporary HTTP failures."""

    response = requests.Response()
    response.status_code = status_code

    error = requests.exceptions.HTTPError(
        "Temporary service failure",
        response=response,
    )

    translated = _translate_http_error(error)

    assert type(translated) is ProviderUnavailableError


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 404],
)
def test_non_retryable_http_errors_remain_non_retryable(
    status_code: int,
) -> None:
    """Preserve non-retryable classifications for ordinary client errors."""

    response = requests.Response()
    response.status_code = status_code

    error = requests.exceptions.HTTPError(
        "Client error",
        response=response,
    )

    translated = _translate_http_error(error)

    assert type(translated) is NonRetryableProviderError


def test_rate_limit_maps_to_structured_failure_code() -> None:
    """Map specialized rate-limit errors before their parent exception."""

    error = ProviderRateLimitedError("Simulated rate limiting")

    code = MarketDataIngestionService._classify_failure(error)

    assert code is IngestionFailureCode.PROVIDER_RATE_LIMITED


def test_unavailability_preserves_existing_failure_code() -> None:
    """Preserve failure classification for ordinary provider outages."""

    error = ProviderUnavailableError("Simulated provider outage")

    code = MarketDataIngestionService._classify_failure(error)

    assert code is IngestionFailureCode.PROVIDER_UNAVAILABLE


def test_http_rate_limit_classification_pipeline() -> None:
    """Translate HTTP 429 into the correct structured ingestion code."""

    response = requests.Response()
    response.status_code = 429

    http_error = requests.exceptions.HTTPError(
        "Too Many Requests",
        response=response,
    )

    provider_error = _translate_http_error(http_error)

    failure_code = MarketDataIngestionService._classify_failure(provider_error)

    assert failure_code is IngestionFailureCode.PROVIDER_RATE_LIMITED
