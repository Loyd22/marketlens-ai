"""Shared HTTP transport for official economic data providers."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from math import ceil
from threading import Lock
from time import monotonic, sleep
from typing import Any, Self
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter

from app.core.config import Settings
from app.economic_context.exceptions import (
    EconomicProviderAuthenticationError,
    EconomicProviderConnectionError,
    EconomicProviderRateLimitedError,
    EconomicProviderTimeoutError,
    EconomicProviderUnavailableError,
    InvalidEconomicContractError,
    InvalidEconomicProviderResponseError,
    NonRetryableEconomicProviderError,
    UnsupportedEconomicProviderRequestError,
)

logger = logging.getLogger(__name__)


# Mga opisyal na host lamang ang maaaring kontakin.
OFFICIAL_ECONOMIC_HOSTS = frozenset(
    {
        "www.bls.gov",
        "api.bls.gov",
        "www.federalreserve.gov",
    }
)

BLS_API_PATHS = frozenset(
    {
        "/publicAPI/v1/timeseries/data",
        "/publicAPI/v1/timeseries/data/",
        "/publicAPI/v2/timeseries/data",
        "/publicAPI/v2/timeseries/data/",
    }
)

HTML_MEDIA_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
    }
)

JSON_MEDIA_TYPES = frozenset(
    {
        "application/json",
    }
)

USER_AGENT = "MarketLens-AI/0.1 (personal economic research)"


def _reject_nonfinite_json(value: str) -> None:
    """Tanggihan ang NaN at Infinity sa provider JSON."""

    raise ValueError("Non-finite JSON value is not supported.")


@dataclass(frozen=True, slots=True)
class EconomicHttpResponse:
    """Naglalaman ng validated HTTP response at retrieval metadata."""

    source_url: str
    retrieved_at: datetime
    status_code: int
    media_type: str
    body: bytes

    def json(self) -> Any:
        """I-decode ang JSON nang hindi nawawala ang decimal precision."""

        if self.media_type != "application/json":
            raise InvalidEconomicProviderResponseError("HTTP response is not JSON.")

        try:
            return json.loads(
                self.body,
                parse_float=Decimal,
                parse_constant=_reject_nonfinite_json,
            )

        except (
            ValueError,
            UnicodeError,
            RecursionError,
        ):
            raise InvalidEconomicProviderResponseError(
                "Provider returned invalid JSON."
            ) from None


class EconomicHttpTransport:
    """Reusable HTTP client para sa economic data providers."""

    def __init__(
        self,
        settings: Settings,
        *,
        allowed_hosts: frozenset[str] = OFFICIAL_ECONOMIC_HOSTS,
    ) -> None:
        """Ihanda ang bounded HTTP transport at connection pool."""

        if (
            not isinstance(allowed_hosts, frozenset)
            or not allowed_hosts
            or not allowed_hosts.issubset(OFFICIAL_ECONOMIC_HOSTS)
        ):
            raise InvalidEconomicContractError("Invalid economic HTTP host allowlist.")

        self._allowed_hosts = allowed_hosts

        self._connect_timeout = settings.economic_connect_timeout_seconds

        self._read_timeout = settings.economic_read_timeout_seconds

        self._max_response_bytes = settings.economic_max_response_bytes

        self._min_request_interval = settings.economic_min_request_interval_seconds

        # Walang hidden automatic HTTP retries.
        self._adapter = HTTPAdapter(max_retries=0)

        self._last_request_by_host: dict[str, float] = {}

        self._lock = Lock()
        self._closed = False

    def __enter__(self) -> Self:
        """Payagan ang transport bilang context manager."""

        if self._closed:
            raise RuntimeError("Economic HTTP transport is closed.")

        return self

    def __exit__(
        self,
        *args: object,
    ) -> None:
        """Isara ang transport pagkatapos gamitin."""

        self.close()

    def close(self) -> None:
        """Isara ang connection pool nang ligtas."""

        with self._lock:
            if not self._closed:
                self._adapter.close()
                self._closed = True

    def _validate_url(
        self,
        url: str,
    ) -> str:
        """Tiyaking HTTPS at official host lamang ang request."""

        if (
            not isinstance(url, str)
            or not url
            or "\\" in url
            or any(ord(character) <= 32 or ord(character) == 127 for character in url)
        ):
            raise UnsupportedEconomicProviderRequestError(
                "Invalid economic provider URL."
            )

        try:
            parsed = urlsplit(url)

            hostname = parsed.hostname

            if (
                parsed.scheme != "https"
                or hostname not in self._allowed_hosts
                or parsed.username is not None
                or parsed.password is not None
                or parsed.port not in {None, 443}
                or parsed.query
                or parsed.fragment
                or "?" in url
                or "#" in url
            ):
                raise ValueError("Unsupported provider URL.")

        except ValueError:
            raise UnsupportedEconomicProviderRequestError(
                "Economic provider URL is not allowed."
            ) from None

        return hostname

    def _pace_request(
        self,
        hostname: str,
    ) -> None:
        """Limitahan ang request frequency sa bawat host."""

        previous = self._last_request_by_host.get(hostname)

        if previous is not None:
            elapsed = monotonic() - previous

            delay = self._min_request_interval - elapsed

            if delay > 0:
                sleep(delay)

        self._last_request_by_host[hostname] = monotonic()

    def _parse_retry_after(
        self,
        value: str | None,
    ) -> int | None:
        """Basahin ang provider cooldown mula sa Retry-After."""

        if value is None:
            return None

        value = value.strip()

        # Maaaring bilang ng seconds ang Retry-After.
        if value.isascii() and value.isdecimal():
            try:
                return int(value)

            except ValueError:
                return None

        # Maaari rin itong HTTP date.
        try:
            retry_at = parsedate_to_datetime(value)

            if retry_at.utcoffset() is None:
                return None

            remaining = (retry_at.astimezone(UTC) - datetime.now(UTC)).total_seconds()

            return max(
                0,
                ceil(remaining),
            )

        except (
            ValueError,
            TypeError,
            OverflowError,
        ):
            return None

    def _validate_status(
        self,
        response: requests.Response,
        hostname: str,
    ) -> None:
        """I-convert ang HTTP status sa tamang provider exception."""

        status = response.status_code

        if status == 200:
            return

        # Host at status lamang ang nilalagay sa logs.
        logger.warning(
            "Economic provider HTTP failure: host=%s status=%s",
            hostname,
            status,
        )

        retry_after = self._parse_retry_after(response.headers.get("Retry-After"))

        if status in {401, 403}:
            raise EconomicProviderAuthenticationError(
                "Economic provider denied access."
            )

        if status == 408:
            raise EconomicProviderTimeoutError("Economic provider reported a timeout.")

        if status == 429:
            raise EconomicProviderRateLimitedError(
                "Economic provider rate limit reached.",
                retry_after_seconds=retry_after,
            )

        if 500 <= status <= 599:
            raise EconomicProviderUnavailableError(
                "Economic provider is temporarily unavailable.",
                retry_after_seconds=retry_after,
            )

        if 300 <= status <= 399:
            raise UnsupportedEconomicProviderRequestError(
                "Economic provider redirects are not supported."
            )

        raise NonRetryableEconomicProviderError(
            f"Economic provider returned HTTP status {status}."
        )

    def _read_body(
        self,
        response: requests.Response,
    ) -> bytes:
        """Basahin ang response habang sinusunod ang size limit."""

        content_encoding = (
            response.headers.get(
                "Content-Encoding",
                "identity",
            )
            .strip()
            .lower()
        )

        # Hindi muna tumatanggap ng compressed responses.
        if content_encoding not in {
            "",
            "identity",
        }:
            raise InvalidEconomicProviderResponseError(
                "Unsupported economic response content encoding."
            )

        content_length = response.headers.get("Content-Length")

        declared_size = None

        if content_length is not None:
            content_length = content_length.strip()

            if (
                not content_length.isascii()
                or not content_length.isdecimal()
                or len(content_length) > 20
            ):
                raise InvalidEconomicProviderResponseError(
                    "Invalid economic response content length."
                )

            declared_size = int(content_length)

            if declared_size > self._max_response_bytes:
                raise InvalidEconomicProviderResponseError(
                    "Economic response exceeds maximum size."
                )

        body = bytearray()

        # I-check ang limit sa bawat chunk, hindi lamang sa headers.
        for chunk in response.iter_content(chunk_size=16 * 1024):
            if not chunk:
                continue

            if len(body) + len(chunk) > self._max_response_bytes:
                raise InvalidEconomicProviderResponseError(
                    "Economic response exceeds maximum size."
                )

            body.extend(chunk)

        if declared_size is not None and len(body) != declared_size:
            raise InvalidEconomicProviderResponseError(
                "Economic response body length does not match "
                "its declared content length."
            )

        if not body:
            raise InvalidEconomicProviderResponseError(
                "Economic provider returned an empty HTTP body."
            )

        return bytes(body)

    def _request(
        self,
        *,
        method: str,
        url: str,
        expected_media_types: frozenset[str],
        payload: dict[str, Any] | None = None,
    ) -> EconomicHttpResponse:
        """Magsagawa ng isang bounded at validated HTTP request."""

        hostname = self._validate_url(url)

        if (
            not isinstance(
                expected_media_types,
                frozenset,
            )
            or not expected_media_types
            or any(
                not isinstance(media_type, str) or not media_type.strip()
                for media_type in expected_media_types
            )
        ):
            raise InvalidEconomicContractError(
                "Expected response media types must be provided."
            )

        try:
            prepared = requests.Request(
                method=method,
                url=url,
                json=payload,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": ", ".join(sorted(expected_media_types)),
                    "Accept-Encoding": "identity",
                },
            ).prepare()

        except (
            requests.RequestException,
            ValueError,
            TypeError,
        ):
            raise UnsupportedEconomicProviderRequestError(
                "Economic HTTP request could not be prepared."
            ) from None

        # I-validate muli ang final prepared request URL.
        if prepared.url is None or self._validate_url(prepared.url) != hostname:
            raise UnsupportedEconomicProviderRequestError(
                "Prepared economic request URL is invalid."
            )

        # Sequential ang requests sa shared transport instance.
        with self._lock:
            if self._closed:
                raise RuntimeError("Economic HTTP transport is closed.")

            self._pace_request(hostname)

            try:
                # Direktang adapter.send para walang redirect handling.
                with self._adapter.send(
                    prepared,
                    stream=True,
                    timeout=(
                        self._connect_timeout,
                        self._read_timeout,
                    ),
                    verify=True,
                    cert=None,
                    proxies={},
                ) as response:
                    self._validate_status(
                        response,
                        hostname,
                    )

                    media_type = (
                        response.headers.get(
                            "Content-Type",
                            "",
                        )
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )

                    if media_type not in expected_media_types:
                        raise InvalidEconomicProviderResponseError(
                            "Unexpected economic response media type."
                        )

                    body = self._read_body(response)

                    return EconomicHttpResponse(
                        source_url=prepared.url,
                        retrieved_at=datetime.now(UTC),
                        status_code=response.status_code,
                        media_type=media_type,
                        body=body,
                    )

            except requests.exceptions.SSLError:
                raise NonRetryableEconomicProviderError(
                    "Economic provider TLS verification failed."
                ) from None

            except requests.exceptions.Timeout:
                raise EconomicProviderTimeoutError(
                    "Economic provider request timed out."
                ) from None

            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
            ):
                raise EconomicProviderConnectionError(
                    "Economic provider connection failed."
                ) from None

            except requests.exceptions.RequestException:
                raise NonRetryableEconomicProviderError(
                    "Economic provider HTTP request failed."
                ) from None

    def get(
        self,
        url: str,
        *,
        expected_media_types: frozenset[str] = HTML_MEDIA_TYPES,
    ) -> EconomicHttpResponse:
        """Kumuha ng official economic document gamit ang GET."""

        return self._request(
            method="GET",
            url=url,
            expected_media_types=expected_media_types,
        )

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
    ) -> EconomicHttpResponse:
        """Magpadala ng JSON request sa approved BLS API."""

        hostname = self._validate_url(url)

        if hostname != "api.bls.gov" or urlsplit(url).path not in BLS_API_PATHS:
            raise UnsupportedEconomicProviderRequestError(
                "Economic JSON POST endpoint is not allowed."
            )

        if not isinstance(payload, dict):
            raise InvalidEconomicContractError(
                "Economic JSON request must be an object."
            )

        return self._request(
            method="POST",
            url=url,
            expected_media_types=JSON_MEDIA_TYPES,
            payload=payload,
        )
