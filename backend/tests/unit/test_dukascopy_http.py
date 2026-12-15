from unittest.mock import Mock

import pytest
import requests
from urllib3.exceptions import MaxRetryError

from app.core.config import Settings
from app.market_data.adapters.dukascopy_http import (
    DukascopyHttpSession,
    create_dukascopy_session,
)


@pytest.fixture
def settings() -> Settings:
    """Create isolated application settings for HTTP tests."""

    return Settings(
        _env_file=None,
        postgres_db="marketlens_test",
        postgres_user="test",
        postgres_password="test",
        dukascopy_connect_timeout_seconds=5.0,
        dukascopy_read_timeout_seconds=30.0,
        dukascopy_http_retries=2,
        dukascopy_retry_backoff_factor=1.0,
        dukascopy_max_request_days=7,
    )


@pytest.fixture
def session(settings: Settings):
    """Create and automatically close a configured HTTP session."""

    with create_dukascopy_session(settings) as http_session:
        yield http_session


def _make_response(status_code: int) -> requests.Response:
    """Construct an HTTP response without making a network request."""

    response = requests.Response()
    response.status_code = status_code
    response.url = "https://example.com"
    response.reason = "Simulated response"

    return response


def test_create_session_returns_correct_type(
    session: DukascopyHttpSession,
) -> None:
    """Verify that the factory creates our custom session."""

    assert isinstance(session, DukascopyHttpSession)
    assert isinstance(session, requests.Session)


def test_session_enforces_configured_timeout(
    session: DukascopyHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that every request receives configured timeout values."""

    response = _make_response(200)

    # Replace the parent request method to prevent network access.
    mock_request = Mock(return_value=response)

    monkeypatch.setattr(
        requests.Session,
        "request",
        mock_request,
    )

    result = session.get("https://example.com")

    assert result is response

    assert mock_request.call_args.kwargs["timeout"] == (
        5.0,
        30.0,
    )


def test_session_overrides_caller_timeout(
    session: DukascopyHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent callers from bypassing the configured timeout policy."""

    mock_request = Mock(return_value=_make_response(200))

    monkeypatch.setattr(
        requests.Session,
        "request",
        mock_request,
    )

    session.get(
        "https://example.com",
        timeout=999,
    )

    assert mock_request.call_args.kwargs["timeout"] == (
        5.0,
        30.0,
    )


def test_session_disables_redirects(
    session: DukascopyHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent automatic redirect following."""

    mock_request = Mock(return_value=_make_response(200))

    monkeypatch.setattr(
        requests.Session,
        "request",
        mock_request,
    )

    session.get(
        "https://example.com",
        allow_redirects=True,
    )

    assert mock_request.call_args.kwargs["allow_redirects"] is False


def test_session_preserves_request_parameters(
    session: DukascopyHttpSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve provider headers and query parameters."""

    mock_request = Mock(return_value=_make_response(200))

    monkeypatch.setattr(
        requests.Session,
        "request",
        mock_request,
    )

    headers = {"Accept": "application/json"}
    params = {"instrument": "XAU/USD"}

    session.get(
        "https://example.com",
        headers=headers,
        params=params,
    )

    assert mock_request.call_args.kwargs["headers"] == headers
    assert mock_request.call_args.kwargs["params"] == params


@pytest.mark.parametrize(
    "status_code",
    [301, 302, 400, 403, 404, 429, 500, 503],
)
def test_session_rejects_unsuccessful_http_responses(
    session: DukascopyHttpSession,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    """Reject redirects and unsuccessful HTTP responses."""

    response = _make_response(status_code)

    monkeypatch.setattr(
        requests.Session,
        "request",
        Mock(return_value=response),
    )

    with pytest.raises(requests.exceptions.HTTPError) as exc_info:
        session.get("https://example.com")

    # Ensure the original HTTP response remains accessible.
    assert exc_info.value.response is response


@pytest.mark.parametrize("scheme", ["http://", "https://"])
def test_session_mounts_retry_policy(
    session: DukascopyHttpSession,
    scheme: str,
) -> None:
    """Verify that the configured retry strategy is mounted."""

    retry = session.get_adapter(scheme).max_retries

    assert retry.total == 2
    assert retry.connect == 2
    assert retry.read == 2
    assert retry.status == 2
    assert retry.other == 0

    assert retry.backoff_factor == 1.0
    assert retry.backoff_max == 30

    assert retry.allowed_methods == frozenset({"GET"})
    assert retry.respect_retry_after_header is False
    assert retry.raise_on_status is False


@pytest.mark.parametrize(
    "status_code",
    [500, 502, 503, 504],
)
def test_retry_policy_accepts_temporary_server_failures(
    session: DukascopyHttpSession,
    status_code: int,
) -> None:
    """Allow status retries for selected temporary server failures."""

    retry = session.get_adapter("https://").max_retries

    assert retry.is_retry("GET", status_code)


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 404, 429],
)
def test_retry_policy_rejects_other_status_codes(
    session: DukascopyHttpSession,
    status_code: int,
) -> None:
    """Avoid automatic HTTP retries for other status failures."""

    retry = session.get_adapter("https://").max_retries

    assert not retry.is_retry(
        "GET",
        status_code,
        has_retry_after=True,
    )


def test_status_retry_policy_rejects_post_requests(
    session: DukascopyHttpSession,
) -> None:
    """Restrict automatic HTTP status retries to GET requests."""

    retry = session.get_adapter("https://").max_retries

    assert not retry.is_retry("POST", 503)


def test_retry_budget_is_exhausted_after_two_retries(
    session: DukascopyHttpSession,
) -> None:
    """Verify that retry attempts cannot exceed the configured budget."""

    retry = session.get_adapter("https://").max_retries

    # Simulate a retryable HTTP 503 response.
    response = Mock()
    response.status = 503
    response.get_redirect_location.return_value = None

    first_retry = retry.increment(
        method="GET",
        url="https://example.com",
        response=response,
    )

    assert first_retry.total == 1

    second_retry = first_retry.increment(
        method="GET",
        url="https://example.com",
        response=response,
    )

    assert second_retry.total == 0

    # A third retry must exceed the permitted retry budget.
    with pytest.raises(MaxRetryError):
        second_retry.increment(
            method="GET",
            url="https://example.com",
            response=response,
        )
