from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.core.config import Settings


class DukascopyHttpSession(requests.Session):
    """Extend Requests with controlled timeouts and HTTP status validation."""

    def __init__(
        self,
        connect_timeout: float,
        read_timeout: float,
    ) -> None:
        """Initialize the HTTP session with configured timeout values."""

        # Initialize the parent Requests session.
        super().__init__()

        # Store the default connection and read timeouts.
        self._timeout = (connect_timeout, read_timeout)

    def request(
        self,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> requests.Response:
        """Execute an HTTP request with timeout and status protection."""

        # Enforce configured timeouts on every request.
        kwargs["timeout"] = self._timeout

        # Reject unexpected redirects rather than following them.
        kwargs["allow_redirects"] = False

        # Execute the original Requests implementation.
        response = super().request(method, url, **kwargs)

        # Reject unsuccessful HTTP responses before JSON parsing.
        response.raise_for_status()

        # Raise an explicit error for unexpected redirects.
        if 300 <= response.status_code < 400:
            raise requests.HTTPError(
                "Unexpected redirect from market data provider",
                response=response,
            )

        return response


def create_dukascopy_session(
    settings: Settings,
) -> DukascopyHttpSession:
    """Create a configured HTTP session for Dukascopy data retrieval."""

    # Configure bounded retries for temporary network failures.
    retry_strategy = Retry(
        total=settings.dukascopy_http_retries,
        connect=settings.dukascopy_http_retries,
        read=settings.dukascopy_http_retries,
        status=settings.dukascopy_http_retries,
        other=0,
        backoff_factor=settings.dukascopy_retry_backoff_factor,
        backoff_max=30,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=False,
        raise_on_status=False,
    )

    # Connect the retry policy to Requests.
    adapter = HTTPAdapter(max_retries=retry_strategy)

    # Create a session using application-configured timeouts.
    session = DukascopyHttpSession(
        connect_timeout=settings.dukascopy_connect_timeout_seconds,
        read_timeout=settings.dukascopy_read_timeout_seconds,
    )

    # Apply the retry policy to HTTP and HTTPS connections.
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    return session
