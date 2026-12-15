from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from json import JSONDecodeError

import dukascopy_python as duka
import requests
from dukascopy_python import instruments
from dukascopy_python.core import Candle

from app.core.config import Settings
from app.market_data.adapters.dukascopy_http import (
    DukascopyHttpSession,
    create_dukascopy_session,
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

# Map supported MarketLens instruments to Dukascopy identifiers.
_INSTRUMENT_MAP: dict[str, str] = {
    "XAU/USD": instruments.I_XAU_USD,
}


# Map MarketLens timeframes to Dukascopy intervals and time units.
_TIMEFRAME_MAP: dict[Timeframe, tuple[int, duka.TimeUnit]] = {
    Timeframe.M1: (1, duka.TimeUnit.MINUTE),
    Timeframe.M5: (5, duka.TimeUnit.MINUTE),
    Timeframe.M15: (15, duka.TimeUnit.MINUTE),
    Timeframe.H1: (1, duka.TimeUnit.HOUR),
    Timeframe.H4: (4, duka.TimeUnit.HOUR),
    Timeframe.D1: (1, duka.TimeUnit.DAY),
}


# Map supported quotation types to Dukascopy offer sides.
_QUOTE_TYPE_MAP: dict[QuoteType, duka.OfferSide] = {
    QuoteType.BID: duka.OfferSide.BID,
    QuoteType.ASK: duka.OfferSide.ASK,
}


# Map supported feed identifiers to Dukascopy feed versions.
_FEED_VERSION_MAP: dict[str, int] = {
    "default": 1,
}


# Define the expected duration of each supported candle period.
_TIMEFRAME_DURATION_MAP: dict[Timeframe, timedelta] = {
    Timeframe.M1: timedelta(minutes=1),
    Timeframe.M5: timedelta(minutes=5),
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


# Identify HTTP failures that may recover after an appropriate delay.
_RETRYABLE_HTTP_STATUS_CODES = frozenset(
    {
        500,
        502,
        503,
        504,
    }
)


# ============================================================
# Provider-specific request parameters
# ============================================================


@dataclass(frozen=True)
class DukascopyRequestParameters:
    """Represent the mapped parameters required by Dukascopy."""

    instrument: str
    interval: int
    time_unit: duka.TimeUnit
    offer_side: duka.OfferSide
    version: int


# ============================================================
# Request mapping
# ============================================================


def _map_request(
    request: MarketDataRequest,
) -> DukascopyRequestParameters:
    """Translate a MarketLens request into Dukascopy parameters."""

    # Resolve the provider-specific instrument identifier.
    instrument = _INSTRUMENT_MAP.get(request.instrument)

    if instrument is None:
        raise UnsupportedProviderRequestError(
            f"Unsupported Dukascopy instrument: {request.instrument}"
        )

    # Resolve the requested feed version.
    version = _FEED_VERSION_MAP.get(request.feed_code)

    if version is None:
        raise UnsupportedProviderRequestError(
            f"Unsupported Dukascopy feed code: {request.feed_code}"
        )

    # Resolve the provider-specific timeframe.
    timeframe = _TIMEFRAME_MAP.get(request.timeframe)

    if timeframe is None:
        raise UnsupportedProviderRequestError(
            f"Unsupported Dukascopy timeframe: {request.timeframe}"
        )

    # Resolve the provider-specific quotation type.
    offer_side = _QUOTE_TYPE_MAP.get(request.quote_type)

    if offer_side is None:
        raise UnsupportedProviderRequestError(
            f"Unsupported Dukascopy quote type: {request.quote_type}"
        )

    # Unpack the interval and time unit from the timeframe mapping.
    interval, time_unit = timeframe

    # Return the translated provider-specific parameters.
    return DukascopyRequestParameters(
        instrument=instrument,
        interval=interval,
        time_unit=time_unit,
        offer_side=offer_side,
        version=version,
    )


# ============================================================
# Candle conversion
# ============================================================


def _to_decimal(value: int | float | Decimal) -> Decimal:
    """Convert provider numeric values into Decimal safely."""

    # Reject unexpected types and boolean values.
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise TypeError("Provider value must be numeric")

    # Avoid introducing unnecessary floating-point artifacts.
    return Decimal(str(value))


def _convert_candle(
    raw_candle: Candle,
    request: MarketDataRequest,
    parameters: DukascopyRequestParameters,
    observed_at: datetime,
) -> ProviderCandle:
    """Convert a Dukascopy candle into a validated application candle."""

    try:
        # Ensure the provider returned the requested candle interval.
        if (
            raw_candle.interval != parameters.interval
            or raw_candle.time_unit != parameters.time_unit
        ):
            raise ValueError("Provider candle timeframe does not match the request")

        # Require a timezone-aware provider timestamp.
        timestamp = raw_candle.timestamp

        if not isinstance(timestamp, datetime):
            raise TypeError("Provider timestamp must be a datetime")

        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("Provider timestamp must be timezone-aware")

        # Normalize the opening timestamp to UTC.
        open_time = timestamp.astimezone(timezone.utc)

        # Reject candles outside the requested historical range.
        if not request.start_time <= open_time < request.end_time:
            raise ValueError("Provider candle is outside the requested date range")

        # Reject candles that have not started at retrieval time.
        if open_time > observed_at:
            raise ValueError("Provider candle has a future opening time")

        # Determine whether the expected candle period has ended.
        duration = _TIMEFRAME_DURATION_MAP[request.timeframe]
        is_complete = open_time + duration <= observed_at

        # Preserve missing volume rather than converting it to zero.
        volume = None if raw_candle.volume is None else _to_decimal(raw_candle.volume)

        # Construct the canonical candle and apply contract validation.
        return ProviderCandle(
            open_time=open_time,
            open=_to_decimal(raw_candle.open),
            high=_to_decimal(raw_candle.high),
            low=_to_decimal(raw_candle.low),
            close=_to_decimal(raw_candle.close),
            volume=volume,
            is_complete=is_complete,
        )

    except (
        AttributeError,
        TypeError,
        ValueError,
        InvalidOperation,
        OverflowError,
    ) as exc:
        # Preserve the original error for debugging.
        raise InvalidProviderResponseError(
            "Dukascopy returned an invalid candle"
        ) from exc


# ============================================================
# HTTP exception translation
# ============================================================


def _translate_http_error(
    error: requests.exceptions.HTTPError,
) -> NonRetryableProviderError | ProviderUnavailableError:
    """Translate HTTP failures into application-level provider errors."""

    response = error.response

    status_code = response.status_code if response is not None else None

    # Distinguish rate limiting from ordinary service unavailability.
    if status_code == 429:
        return ProviderRateLimitedError(
            "Dukascopy temporarily unavailable due to rate limiting (HTTP 429)"
        )

    # Classify temporary service failures.
    if status_code in _RETRYABLE_HTTP_STATUS_CODES:
        return ProviderUnavailableError(
            f"Dukascopy temporarily unavailable (HTTP {status_code})"
        )

    # Reject other HTTP failures without automatic retries.
    return NonRetryableProviderError(
        f"Dukascopy HTTP request failed (status: {status_code})"
    )


# ============================================================
# Concrete Dukascopy provider
# ============================================================


class DukascopyProvider(MarketDataProvider):
    """Retrieve historical market candles through the Dukascopy feed."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the provider with application configuration."""

        self._settings = settings

    @property
    def provider_code(self) -> str:
        """Return the stable identifier of the Dukascopy provider."""

        return "dukascopy"

    def _validate_request_window(
        self,
        request: MarketDataRequest,
    ) -> None:
        """Reject historical requests exceeding the configured limit."""

        # Calculate the duration of the requested historical range.
        requested_duration = request.end_time - request.start_time

        # Resolve the maximum permitted request duration.
        maximum_duration = timedelta(days=self._settings.dukascopy_max_request_days)

        if requested_duration > maximum_duration:
            raise UnsupportedProviderRequestError(
                "Dukascopy request exceeds the maximum duration of "
                f"{self._settings.dukascopy_max_request_days} days"
            )

    def _create_session(self) -> DukascopyHttpSession:
        """Create a configured session for the external library."""

        return create_dukascopy_session(self._settings)

    def _fetch_raw_candles(
        self,
        request: MarketDataRequest,
        parameters: DukascopyRequestParameters,
    ) -> list[Candle]:
        """Retrieve raw candles and translate known external failures."""

        try:
            # Retrieve candles through the configured HTTP session.
            raw_candles = list(
                duka.fetch_candles(
                    instrument=parameters.instrument,
                    interval=parameters.interval,
                    time_unit=parameters.time_unit,
                    offer_side=parameters.offer_side,
                    start=request.start_time,
                    end=request.end_time,
                    version=parameters.version,
                    create_session=self._create_session,
                )
            )

        except JSONDecodeError as exc:
            # Reject malformed JSON returned by the provider.
            raise InvalidProviderResponseError(
                "Dukascopy returned malformed JSON"
            ) from exc

        except requests.exceptions.Timeout as exc:
            # Translate connection and read timeouts.
            raise ProviderTimeoutError("Dukascopy request timed out") from exc

        except requests.exceptions.SSLError as exc:
            # Certificate and TLS failures require investigation.
            raise NonRetryableProviderError("Dukascopy SSL connection failed") from exc

        except requests.exceptions.HTTPError as exc:
            # Classify the failure using its HTTP status code.
            raise _translate_http_error(exc) from exc

        except requests.exceptions.ConnectionError as exc:
            # Translate other network connection failures.
            raise ProviderConnectionError(
                "Could not establish or maintain a Dukascopy connection"
            ) from exc

        except requests.exceptions.RequestException as exc:
            # Stop automatic retries for unclassified request failures.
            raise NonRetryableProviderError(
                "Unexpected Dukascopy HTTP request failure"
            ) from exc

        except (
            TypeError,
            ValueError,
            IndexError,
            KeyError,
            OverflowError,
        ) as exc:
            # Handle known failures from the external response parser.
            raise InvalidProviderResponseError(
                "Dukascopy failed to parse historical candle data"
            ) from exc

        return raw_candles

    def fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Retrieve and standardize historical Dukascopy candles."""

        # Reject oversized requests before accessing the network.
        self._validate_request_window(request)

        # Translate the request into provider-specific parameters.
        parameters = _map_request(request)

        # Capture a consistent reference for candle completeness.
        observed_at = datetime.now(timezone.utc)

        # Reject historical requests extending into the future.
        if request.end_time > observed_at:
            raise UnsupportedProviderRequestError(
                "Historical request end time cannot be in the future"
            )

        # Delegate retrieval and external exception translation.
        raw_candles = self._fetch_raw_candles(
            request=request,
            parameters=parameters,
        )

        # Convert external candles into canonical application candles.
        candles: list[ProviderCandle] = [
            _convert_candle(
                raw_candle=raw_candle,
                request=request,
                parameters=parameters,
                observed_at=observed_at,
            )
            for raw_candle in raw_candles
        ]

        # Ensure chronological ordering.
        candles.sort(key=lambda candle: candle.open_time)

        # Reject duplicate candle timestamps.
        for previous, current in zip(candles, candles[1:]):
            if previous.open_time == current.open_time:
                raise InvalidProviderResponseError(
                    "Dukascopy returned duplicate candle timestamps"
                )

        return candles
