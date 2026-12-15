from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from json import JSONDecodeError
from unittest.mock import Mock

import dukascopy_python as duka
import pytest
import requests
from dukascopy_python import instruments
from dukascopy_python.core import Candle

from app.core.config import Settings
from app.market_data.adapters import dukascopy as adapter
from app.market_data.adapters.dukascopy import (
    DukascopyProvider,
    _convert_candle,
    _map_request,
)
from app.market_data.adapters.dukascopy_http import (
    DukascopyHttpSession,
)
from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    InvalidProviderResponseError,
    NonRetryableProviderError,
    ProviderConnectionError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedProviderRequestError,
)
from app.market_data.provider import MarketDataProvider


@pytest.fixture
def settings() -> Settings:
    """Create isolated provider settings without database access."""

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
def provider(settings: Settings) -> DukascopyProvider:
    """Create a concrete provider for testing."""

    return DukascopyProvider(settings)


@pytest.fixture
def market_request() -> MarketDataRequest:
    """Create a valid historical market data request."""

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 17, tzinfo=timezone.utc),
    )


@pytest.fixture
def raw_candle(market_request: MarketDataRequest) -> Candle:
    """Create a valid external Dukascopy candle."""

    return Candle(
        timestamp=market_request.start_time,
        open=3899.992,
        high=3900.252,
        low=3882.325,
        close=3888.943,
        volume=3.68862,
        time_unit=duka.TimeUnit.HOUR,
        interval=1,
    )


@pytest.fixture
def mock_fetch(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Replace the external retrieval function with a controlled mock."""

    mocked = Mock(return_value=[])

    monkeypatch.setattr(
        adapter.duka,
        "fetch_candles",
        mocked,
    )

    return mocked


# ============================================================
# Provider identity and request mapping
# ============================================================


def test_provider_implements_interface(
    provider: DukascopyProvider,
) -> None:
    """Verify the concrete provider implements our abstract interface."""

    assert isinstance(provider, MarketDataProvider)
    assert provider.provider_code == "dukascopy"


@pytest.mark.parametrize(
    "timeframe,interval,time_unit",
    [
        (Timeframe.M1, 1, duka.TimeUnit.MINUTE),
        (Timeframe.M5, 5, duka.TimeUnit.MINUTE),
        (Timeframe.M15, 15, duka.TimeUnit.MINUTE),
        (Timeframe.H1, 1, duka.TimeUnit.HOUR),
        (Timeframe.H4, 4, duka.TimeUnit.HOUR),
        (Timeframe.D1, 1, duka.TimeUnit.DAY),
    ],
)
def test_maps_supported_timeframes(
    market_request: MarketDataRequest,
    timeframe: Timeframe,
    interval: int,
    time_unit: duka.TimeUnit,
) -> None:
    """Verify all six application timeframe mappings."""

    request = replace(
        market_request,
        timeframe=timeframe,
    )

    parameters = _map_request(request)

    assert parameters.interval == interval
    assert parameters.time_unit == time_unit


@pytest.mark.parametrize(
    "quote_type,offer_side",
    [
        (QuoteType.BID, duka.OfferSide.BID),
        (QuoteType.ASK, duka.OfferSide.ASK),
    ],
)
def test_maps_supported_quote_types(
    market_request: MarketDataRequest,
    quote_type: QuoteType,
    offer_side: duka.OfferSide,
) -> None:
    """Verify bid and ask mappings."""

    request = replace(
        market_request,
        quote_type=quote_type,
    )

    assert _map_request(request).offer_side == offer_side


def test_maps_instrument_and_feed(
    market_request: MarketDataRequest,
) -> None:
    """Verify gold instrument and default feed mapping."""

    parameters = _map_request(market_request)

    assert parameters.instrument == instruments.I_XAU_USD
    assert parameters.version == 1


def test_mapped_parameters_are_immutable(
    market_request: MarketDataRequest,
) -> None:
    """Prevent accidental changes to translated parameters."""

    parameters = _map_request(market_request)

    with pytest.raises(FrozenInstanceError):
        parameters.interval = 5


@pytest.mark.parametrize(
    "changes",
    [
        {"instrument": "EUR/USD"},
        {"feed_code": "unknown"},
        {"quote_type": QuoteType.MID},
    ],
)
def test_rejects_unsupported_requests_before_network_access(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
    changes: dict[str, object],
) -> None:
    """Reject unsupported requests without accessing the provider."""

    request = replace(market_request, **changes)

    with pytest.raises(UnsupportedProviderRequestError):
        provider.fetch_candles(request)

    mock_fetch.assert_not_called()

    # ============================================================


# Request boundaries and external retrieval
# ============================================================


def test_rejects_oversized_request(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Reject requests exceeding the seven-day limit."""

    request = replace(
        market_request,
        end_time=market_request.start_time + timedelta(days=7, microseconds=1),
    )

    with pytest.raises(
        UnsupportedProviderRequestError,
        match="maximum duration",
    ):
        provider.fetch_candles(request)

    mock_fetch.assert_not_called()


def test_accepts_exact_maximum_request_window(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Accept a request lasting exactly seven days."""

    request = replace(
        market_request,
        end_time=market_request.start_time + timedelta(days=7),
    )

    assert provider.fetch_candles(request) == []

    mock_fetch.assert_called_once()


def test_rejects_future_request(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Reject historical ranges extending into the future."""

    start = datetime.now(timezone.utc) + timedelta(days=1)

    request = replace(
        market_request,
        start_time=start,
        end_time=start + timedelta(hours=1),
    )

    with pytest.raises(
        UnsupportedProviderRequestError,
        match="future",
    ):
        provider.fetch_candles(request)

    mock_fetch.assert_not_called()


def test_provider_respects_custom_request_limit(
    settings: Settings,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Verify that the adapter uses the supplied configuration."""

    custom_settings = settings.model_copy(update={"dukascopy_max_request_days": 1})

    provider = DukascopyProvider(custom_settings)

    request = replace(
        market_request,
        end_time=market_request.start_time + timedelta(days=2),
    )

    with pytest.raises(UnsupportedProviderRequestError):
        provider.fetch_candles(request)

    mock_fetch.assert_not_called()


def test_provider_passes_correct_external_arguments(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Verify the translated arguments sent to Dukascopy."""

    provider.fetch_candles(market_request)

    mock_fetch.assert_called_once_with(
        instrument=instruments.I_XAU_USD,
        interval=1,
        time_unit=duka.TimeUnit.HOUR,
        offer_side=duka.OfferSide.BID,
        start=market_request.start_time,
        end=market_request.end_time,
        version=1,
        create_session=provider._create_session,
    )


def test_provider_passes_working_session_factory(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Verify that the supplied callable creates our HTTP session."""

    provider.fetch_candles(market_request)

    factory = mock_fetch.call_args.kwargs["create_session"]

    assert callable(factory)

    with factory() as session:
        assert isinstance(
            session,
            DukascopyHttpSession,
        )


def test_provider_accepts_empty_response(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Allow empty results without claiming complete market coverage."""

    assert provider.fetch_candles(market_request) == []

    mock_fetch.assert_called_once()

    # ============================================================


# Candle conversion and financial integrity
# ============================================================


def test_provider_returns_canonical_candle(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Convert an external candle into the application contract."""

    mock_fetch.return_value = [raw_candle]

    candles = provider.fetch_candles(market_request)

    assert len(candles) == 1

    candle = candles[0]

    assert isinstance(candle, ProviderCandle)
    assert candle.open_time == market_request.start_time
    assert candle.open_time.tzinfo is timezone.utc

    assert candle.open == Decimal("3899.992")
    assert candle.high == Decimal("3900.252")
    assert candle.low == Decimal("3882.325")
    assert candle.close == Decimal("3888.943")
    assert candle.volume == Decimal("3.68862")

    assert candle.is_complete is True


@pytest.mark.parametrize(
    "volume,expected",
    [
        (None, None),
        (0.0, Decimal("0")),
        (1.25, Decimal("1.25")),
    ],
)
def test_provider_preserves_volume_semantics(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
    volume: float | None,
    expected: Decimal | None,
) -> None:
    """Distinguish missing volume from actual zero volume."""

    mock_fetch.return_value = [replace(raw_candle, volume=volume)]

    candle = provider.fetch_candles(market_request)[0]

    assert candle.volume == expected


def test_provider_normalizes_timestamp_to_utc(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Normalize equivalent timezone-aware timestamps to UTC."""

    philippine_timezone = timezone(timedelta(hours=8))

    mock_fetch.return_value = [
        replace(
            raw_candle,
            timestamp=raw_candle.timestamp.astimezone(philippine_timezone),
        )
    ]

    candle = provider.fetch_candles(market_request)[0]

    assert candle.open_time == raw_candle.timestamp
    assert candle.open_time.tzinfo is timezone.utc


@pytest.mark.parametrize(
    "changes",
    [
        {"open": 0.0},
        {"high": 3800.0},
        {"low": 4000.0},
        {"close": float("nan")},
        {"close": float("inf")},
        {"open": True},
        {"open": "3899.992"},
        {"volume": -1.0},
        {"volume": float("nan")},
        {"interval": 4},
        {"time_unit": duka.TimeUnit.MINUTE},
        {"timestamp": datetime(2026, 11, 16)},
        {"timestamp": "2026-11-16"},
    ],
)
def test_provider_rejects_invalid_candles(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
    changes: dict[str, object],
) -> None:
    """Reject malformed or financially invalid provider candles."""

    mock_fetch.return_value = [replace(raw_candle, **changes)]

    with pytest.raises(InvalidProviderResponseError) as exc_info:
        provider.fetch_candles(market_request)

    assert exc_info.value.__cause__ is not None


@pytest.mark.parametrize("boundary", ["before_start", "at_end"])
def test_provider_rejects_out_of_range_candles(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
    boundary: str,
) -> None:
    """Enforce the start-inclusive and end-exclusive date range."""

    timestamp = (
        market_request.start_time - timedelta(hours=1)
        if boundary == "before_start"
        else market_request.end_time
    )

    mock_fetch.return_value = [replace(raw_candle, timestamp=timestamp)]

    with pytest.raises(InvalidProviderResponseError):
        provider.fetch_candles(market_request)


# ============================================================
# Temporal candle completeness
# ============================================================


@pytest.mark.parametrize(
    "elapsed_minutes,expected",
    [
        (0, False),
        (30, False),
        (59, False),
        (60, True),
        (61, True),
    ],
)
def test_candle_temporal_completeness(
    market_request: MarketDataRequest,
    raw_candle: Candle,
    elapsed_minutes: int,
    expected: bool,
) -> None:
    """Verify the exact candle closing-time boundary."""

    observed_at = raw_candle.timestamp + timedelta(minutes=elapsed_minutes)

    candle = _convert_candle(
        raw_candle=raw_candle,
        request=market_request,
        parameters=_map_request(market_request),
        observed_at=observed_at,
    )

    assert candle.is_complete is expected


@pytest.mark.parametrize(
    "timeframe,duration",
    [
        (Timeframe.M1, timedelta(minutes=1)),
        (Timeframe.M5, timedelta(minutes=5)),
        (Timeframe.M15, timedelta(minutes=15)),
        (Timeframe.H1, timedelta(hours=1)),
        (Timeframe.H4, timedelta(hours=4)),
        (Timeframe.D1, timedelta(days=1)),
    ],
)
def test_completeness_for_all_timeframes(
    market_request: MarketDataRequest,
    raw_candle: Candle,
    timeframe: Timeframe,
    duration: timedelta,
) -> None:
    """Verify closing-time calculations for every supported timeframe."""

    request = replace(
        market_request,
        timeframe=timeframe,
    )

    parameters = _map_request(request)

    candle = replace(
        raw_candle,
        interval=parameters.interval,
        time_unit=parameters.time_unit,
    )

    before_close = _convert_candle(
        raw_candle=candle,
        request=request,
        parameters=parameters,
        observed_at=candle.timestamp + duration - timedelta(microseconds=1),
    )

    at_close = _convert_candle(
        raw_candle=candle,
        request=request,
        parameters=parameters,
        observed_at=candle.timestamp + duration,
    )

    assert before_close.is_complete is False
    assert at_close.is_complete is True


def test_rejects_candle_with_future_opening_time(
    market_request: MarketDataRequest,
    raw_candle: Candle,
) -> None:
    """Reject candles that have not opened at observation time."""

    with pytest.raises(InvalidProviderResponseError):
        _convert_candle(
            raw_candle=raw_candle,
            request=market_request,
            parameters=_map_request(market_request),
            observed_at=raw_candle.timestamp - timedelta(seconds=1),
        )


# ============================================================
# Historical batch integrity
# ============================================================


def test_provider_sorts_candles_chronologically(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Return candles in chronological order."""

    later_candle = replace(
        raw_candle,
        timestamp=raw_candle.timestamp + timedelta(hours=1),
    )

    # Simulate an incorrectly ordered provider response.
    mock_fetch.return_value = [
        later_candle,
        raw_candle,
    ]

    candles = provider.fetch_candles(market_request)

    assert [candle.open_time for candle in candles] == [
        raw_candle.timestamp,
        later_candle.timestamp,
    ]


def test_provider_rejects_duplicate_timestamps(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Reject candles sharing the same opening timestamp."""

    mock_fetch.return_value = [
        raw_candle,
        replace(raw_candle),
    ]

    with pytest.raises(
        InvalidProviderResponseError,
        match="duplicate",
    ):
        provider.fetch_candles(market_request)


def test_provider_rejects_conflicting_duplicate_candles(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Reject different prices associated with the same timestamp."""

    conflicting_candle = replace(
        raw_candle,
        close=3890.0,
    )

    mock_fetch.return_value = [
        raw_candle,
        conflicting_candle,
    ]

    with pytest.raises(
        InvalidProviderResponseError,
        match="duplicate",
    ):
        provider.fetch_candles(market_request)


def test_invalid_candle_rejects_entire_batch(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    raw_candle: Candle,
    mock_fetch: Mock,
) -> None:
    """Prevent a partially validated batch from being returned."""

    invalid_candle = replace(
        raw_candle,
        timestamp=raw_candle.timestamp + timedelta(hours=1),
        high=0.0,
    )

    mock_fetch.return_value = [
        raw_candle,
        invalid_candle,
    ]

    with pytest.raises(InvalidProviderResponseError):
        provider.fetch_candles(market_request)


# ============================================================
# External exception translation
# ============================================================


@pytest.mark.parametrize(
    "external_error,expected_error",
    [
        (
            requests.exceptions.ConnectTimeout("timeout"),
            ProviderTimeoutError,
        ),
        (
            requests.exceptions.ReadTimeout("timeout"),
            ProviderTimeoutError,
        ),
        (
            requests.exceptions.ConnectionError("connection"),
            ProviderConnectionError,
        ),
        (
            requests.exceptions.SSLError("certificate"),
            NonRetryableProviderError,
        ),
        (
            requests.exceptions.RequestException("request"),
            NonRetryableProviderError,
        ),
        (
            JSONDecodeError("Invalid JSON", "", 0),
            InvalidProviderResponseError,
        ),
        (
            IndexError("Malformed candle row"),
            InvalidProviderResponseError,
        ),
        (
            KeyError("Missing response field"),
            InvalidProviderResponseError,
        ),
        (
            TypeError("Invalid response structure"),
            InvalidProviderResponseError,
        ),
        (
            ValueError("Invalid response value"),
            InvalidProviderResponseError,
        ),
        (
            OverflowError("Invalid timestamp"),
            InvalidProviderResponseError,
        ),
    ],
)
def test_provider_translates_external_exceptions(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
    external_error: Exception,
    expected_error: type[Exception],
) -> None:
    """Translate known external failures and preserve their cause."""

    mock_fetch.side_effect = external_error

    with pytest.raises(expected_error) as exc_info:
        provider.fetch_candles(market_request)

    # Require the exact expected exception classification.
    assert type(exc_info.value) is expected_error

    # Preserve the underlying exception for debugging.
    assert exc_info.value.__cause__ is external_error

    mock_fetch.assert_called_once()


@pytest.mark.parametrize(
    "status_code,expected_error",
    [
        (429, ProviderRateLimitedError),
        (500, ProviderUnavailableError),
        (502, ProviderUnavailableError),
        (503, ProviderUnavailableError),
        (504, ProviderUnavailableError),
        (302, NonRetryableProviderError),
        (400, NonRetryableProviderError),
        (401, NonRetryableProviderError),
        (403, NonRetryableProviderError),
        (404, NonRetryableProviderError),
    ],
)
def test_provider_translates_http_status_errors(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
    status_code: int,
    expected_error: type[Exception],
) -> None:
    """Translate HTTP errors using the configured status policy."""

    response = requests.Response()
    response.status_code = status_code

    external_error = requests.exceptions.HTTPError(response=response)

    mock_fetch.side_effect = external_error

    with pytest.raises(expected_error) as exc_info:
        provider.fetch_candles(market_request)

    assert type(exc_info.value) is expected_error
    assert exc_info.value.__cause__ is external_error


def test_provider_preserves_retry_after_header(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Preserve rate-limit metadata through exception chaining."""

    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = "60"

    external_error = requests.exceptions.HTTPError(response=response)

    mock_fetch.side_effect = external_error

    with pytest.raises(ProviderUnavailableError) as exc_info:
        provider.fetch_candles(market_request)

    cause = exc_info.value.__cause__

    assert isinstance(cause, requests.exceptions.HTTPError)
    assert cause.response is not None
    assert cause.response.headers["Retry-After"] == "60"


def test_http_error_without_response_is_non_retryable(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Handle HTTP exceptions with no attached response."""

    mock_fetch.side_effect = requests.exceptions.HTTPError("Missing response")

    with pytest.raises(NonRetryableProviderError):
        provider.fetch_candles(market_request)


def test_unexpected_programming_error_propagates(
    provider: DukascopyProvider,
    market_request: MarketDataRequest,
    mock_fetch: Mock,
) -> None:
    """Avoid hiding unexpected errors behind provider classifications."""

    mock_fetch.side_effect = NameError("Unexpected bug")

    with pytest.raises(NameError, match="Unexpected bug"):
        provider.fetch_candles(market_request)
