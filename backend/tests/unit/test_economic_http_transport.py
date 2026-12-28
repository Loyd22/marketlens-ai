"""Unit tests for the economic HTTP transport."""

from unittest.mock import Mock

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from app.core.config import Settings
from app.economic_context import http_transport
from app.economic_context.exceptions import (
    EconomicProviderAuthenticationError,
    EconomicProviderConnectionError,
    EconomicProviderRateLimitedError,
    EconomicProviderTimeoutError,
    EconomicProviderUnavailableError,
    InvalidEconomicProviderResponseError,
    NonRetryableEconomicProviderError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)

BLS_CALENDAR_URL = "https://www.bls.gov/schedule/news_release/cpi.htm"

BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"

FED_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"


class FakeHttpResponse:
    """Synthetic HTTP response na walang external network call."""

    def __init__(
        self,
        *,
        status_code=200,
        headers=None,
        chunks=None,
    ):
        """Ihanda ang synthetic HTTP response."""

        self.status_code = status_code

        self.headers = CaseInsensitiveDict(
            headers
            if headers is not None
            else {
                "Content-Type": "text/html",
            }
        )

        self.chunks = chunks if chunks is not None else [b"<html>Test content</html>"]

        self.closed = False
        self.iterated = False

    def __enter__(self):
        """Ibalik ang response context."""

        return self

    def __exit__(self, *args):
        """Isara ang synthetic response."""

        self.closed = True

    def iter_content(
        self,
        chunk_size,
    ):
        """Magbigay ng synthetic response chunks."""

        self.iterated = True

        yield from self.chunks


@pytest.fixture
def transport():
    """Gumawa ng isolated transport para sa unit tests."""

    settings = Settings(
        _env_file=None,
        postgres_db="unit_test",
        postgres_user="test_user",
        postgres_password="test_password",
        economic_connect_timeout_seconds=5,
        economic_read_timeout_seconds=20,
        economic_max_response_bytes=1024,
        economic_min_request_interval_seconds=1,
    )

    with EconomicHttpTransport(settings) as client:
        yield client


def mock_response(
    monkeypatch,
    response,
):
    """Palitan ang real HTTP send gamit ang synthetic response."""

    sender = Mock(return_value=response)

    monkeypatch.setattr(
        http_transport.HTTPAdapter,
        "send",
        sender,
    )

    return sender


def test_get_html_response(
    monkeypatch,
    transport,
):
    """Dapat makuha ang valid HTML response."""

    response = FakeHttpResponse()

    sender = mock_response(
        monkeypatch,
        response,
    )

    result = transport.get(BLS_CALENDAR_URL)

    assert result.status_code == 200
    assert result.media_type == "text/html"
    assert result.body == b"<html>Test content</html>"
    assert result.retrieved_at.utcoffset() is not None

    assert response.closed is True

    sender.assert_called_once()


def test_http_security_options(
    monkeypatch,
    transport,
):
    """Dapat enabled ang TLS at configured ang timeouts."""

    sender = mock_response(
        monkeypatch,
        FakeHttpResponse(),
    )

    transport.get(BLS_CALENDAR_URL)

    prepared = sender.call_args.args[0]
    options = sender.call_args.kwargs

    assert prepared.method == "GET"
    assert prepared.url == BLS_CALENDAR_URL
    assert prepared.headers["Accept-Encoding"] == "identity"

    assert options["verify"] is True
    assert options["stream"] is True
    assert options["timeout"] == (5, 20)
    assert options["proxies"] == {}


def test_post_json_response(
    monkeypatch,
    transport,
):
    """Dapat makapag-send ng JSON sa approved BLS endpoint."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "application/json",
        },
        chunks=[b'{"status": "REQUEST_SUCCEEDED"}'],
    )

    sender = mock_response(
        monkeypatch,
        response,
    )

    result = transport.post_json(
        BLS_API_URL,
        {
            "seriesid": ["CUUR0000SA0"],
        },
    )

    prepared = sender.call_args.args[0]

    assert prepared.method == "POST"

    assert result.json()["status"] == ("REQUEST_SUCCEEDED")


@pytest.mark.parametrize(
    "url",
    [
        "http://www.bls.gov/",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://www.bls.gov.example.com/",
        "https://user:password@www.bls.gov/",
        "https://www.bls.gov:8080/",
        "https://www.bls.gov/?api_key=secret",
        "https://www.bls.gov/#fragment",
    ],
)
def test_reject_unsafe_url(
    monkeypatch,
    transport,
    url,
):
    """Hindi dapat mag-network request sa unsafe destination."""

    sender = mock_response(
        monkeypatch,
        FakeHttpResponse(),
    )

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        transport.get(url)

    sender.assert_not_called()


def test_reject_unapproved_post_endpoint(
    monkeypatch,
    transport,
):
    """Hindi maaaring mag-POST sa arbitrary provider endpoint."""

    sender = mock_response(
        monkeypatch,
        FakeHttpResponse(),
    )

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        transport.post_json(
            FED_CALENDAR_URL,
            {"value": "synthetic"},
        )

    sender.assert_not_called()


@pytest.mark.parametrize(
    "status_code,exception_type",
    [
        (
            401,
            EconomicProviderAuthenticationError,
        ),
        (
            403,
            EconomicProviderAuthenticationError,
        ),
        (
            408,
            EconomicProviderTimeoutError,
        ),
        (
            429,
            EconomicProviderRateLimitedError,
        ),
        (
            500,
            EconomicProviderUnavailableError,
        ),
        (
            503,
            EconomicProviderUnavailableError,
        ),
        (
            302,
            UnsupportedEconomicProviderRequestError,
        ),
        (
            404,
            NonRetryableEconomicProviderError,
        ),
    ],
)
def test_http_status_mapping(
    monkeypatch,
    transport,
    status_code,
    exception_type,
):
    """Dapat tama ang HTTP status exception mapping."""

    response = FakeHttpResponse(status_code=status_code)

    sender = mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(exception_type):
        transport.get(BLS_CALENDAR_URL)

    assert response.closed is True

    # Hindi dapat basahin ang error response body.
    assert response.iterated is False

    # Walang automatic retry.
    sender.assert_called_once()


def test_preserve_retry_after(
    monkeypatch,
    transport,
):
    """Dapat mapanatili ang provider cooldown information."""

    response = FakeHttpResponse(
        status_code=429,
        headers={
            "Retry-After": "60",
        },
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(EconomicProviderRateLimitedError) as captured:
        transport.get(BLS_CALENDAR_URL)

    assert captured.value.retry_after_seconds == 60


def test_missing_retry_after_is_unknown(
    monkeypatch,
    transport,
):
    """Hindi dapat mag-imbento ng provider cooldown."""

    response = FakeHttpResponse(
        status_code=429,
        headers={},
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(EconomicProviderRateLimitedError) as captured:
        transport.get(BLS_CALENDAR_URL)

    assert captured.value.retry_after_seconds is None


def test_parse_http_date_retry_after(
    monkeypatch,
    transport,
):
    """Dapat suportado ang HTTP date cooldown."""

    response = FakeHttpResponse(
        status_code=503,
        headers={
            "Retry-After": "Wed, 01 Jan 2020 00:00:00 GMT",
        },
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(EconomicProviderUnavailableError) as captured:
        transport.get(BLS_CALENDAR_URL)

    assert captured.value.retry_after_seconds == 0


def test_reject_large_content_length(
    monkeypatch,
    transport,
):
    """Dapat tanggihan ang oversized declared response."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "text/html",
            "Content-Length": "2048",
        }
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)

    assert response.iterated is False
    assert response.closed is True


def test_reject_large_streamed_body(
    monkeypatch,
    transport,
):
    """Dapat limitado ang actual streamed response size."""

    response = FakeHttpResponse(
        chunks=[
            b"a" * 800,
            b"b" * 800,
        ],
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)

    assert response.closed is True


def test_reject_content_length_mismatch(
    monkeypatch,
    transport,
):
    """Dapat tugma ang actual at declared response length."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "text/html",
            "Content-Length": "100",
        },
        chunks=[b"short"],
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)


def test_reject_unexpected_media_type(
    monkeypatch,
    transport,
):
    """Dapat tugma ang content type sa requested document."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "application/octet-stream",
        },
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)


def test_reject_compressed_response(
    monkeypatch,
    transport,
):
    """Hindi dapat basahin ang unsupported compressed body."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "text/html",
            "Content-Encoding": "gzip",
        },
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)

    assert response.iterated is False


def test_reject_empty_http_body(
    monkeypatch,
    transport,
):
    """Hindi dapat ituring na valid data ang empty HTTP body."""

    response = FakeHttpResponse(
        chunks=[],
    )

    mock_response(
        monkeypatch,
        response,
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        transport.get(BLS_CALENDAR_URL)


@pytest.mark.parametrize(
    "body",
    [
        b"invalid JSON",
        b'{"value": NaN}',
        b'{"value": Infinity}',
    ],
)
def test_reject_invalid_json(
    monkeypatch,
    transport,
    body,
):
    """Dapat tanggihan ang malformed o non-finite JSON."""

    response = FakeHttpResponse(
        headers={
            "Content-Type": "application/json",
        },
        chunks=[body],
    )

    mock_response(
        monkeypatch,
        response,
    )

    result = transport.post_json(
        BLS_API_URL,
        {},
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        result.json()


def test_timeout_mapping(
    monkeypatch,
    transport,
):
    """Dapat mapped ang network timeout sa domain exception."""

    sender = Mock(
        side_effect=requests.exceptions.Timeout(
            "Sensitive underlying request information."
        )
    )

    monkeypatch.setattr(
        http_transport.HTTPAdapter,
        "send",
        sender,
    )

    with pytest.raises(EconomicProviderTimeoutError) as captured:
        transport.get(BLS_CALENDAR_URL)

    assert "Sensitive" not in str(captured.value)

    sender.assert_called_once()


def test_connection_error_mapping(
    monkeypatch,
    transport,
):
    """Dapat mapped ang network connection failure."""

    sender = Mock(side_effect=requests.exceptions.ConnectionError("Connection failed"))

    monkeypatch.setattr(
        http_transport.HTTPAdapter,
        "send",
        sender,
    )

    with pytest.raises(EconomicProviderConnectionError):
        transport.get(BLS_CALENDAR_URL)


def test_tls_error_is_non_retryable(
    monkeypatch,
    transport,
):
    """Hindi dapat i-bypass o awtomatikong i-retry ang TLS error."""

    sender = Mock(
        side_effect=requests.exceptions.SSLError("Certificate verification failed")
    )

    monkeypatch.setattr(
        http_transport.HTTPAdapter,
        "send",
        sender,
    )

    with pytest.raises(NonRetryableEconomicProviderError):
        transport.get(BLS_CALENDAR_URL)

    sender.assert_called_once()


def test_request_pacing(
    monkeypatch,
    transport,
):
    """Dapat may minimum interval ang same-host requests."""

    times = iter(
        [
            10.0,
            10.25,
            11.0,
        ]
    )

    monkeypatch.setattr(
        http_transport,
        "monotonic",
        lambda: next(times),
    )

    sleeper = Mock()

    monkeypatch.setattr(
        http_transport,
        "sleep",
        sleeper,
    )

    def send(*args, **kwargs):
        """Magbalik ng bagong synthetic response bawat request."""

        return FakeHttpResponse()

    monkeypatch.setattr(
        http_transport.HTTPAdapter,
        "send",
        send,
    )

    transport.get(BLS_CALENDAR_URL)
    transport.get(BLS_CALENDAR_URL)

    sleeper.assert_called_once_with(pytest.approx(0.75))


def test_closed_transport_rejects_requests(
    monkeypatch,
    transport,
):
    """Hindi dapat mag-request gamit ang closed transport."""

    sender = mock_response(
        monkeypatch,
        FakeHttpResponse(),
    )

    transport.close()

    with pytest.raises(RuntimeError):
        transport.get(BLS_CALENDAR_URL)

    sender.assert_not_called()
