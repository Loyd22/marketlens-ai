from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum


class Timeframe(StrEnum):
    """Define the supported market candle timeframes."""

    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"


class QuoteType(StrEnum):
    """Define the supported market price quote types."""

    BID = "bid"
    ASK = "ask"
    MID = "mid"


@dataclass(frozen=True)
class MarketDataRequest:
    """Represent a provider-independent historical candle request."""

    instrument: str
    feed_code: str
    timeframe: Timeframe
    quote_type: QuoteType
    start_time: datetime
    end_time: datetime

    def __post_init__(self) -> None:
        """Validate and normalize the request after initialization."""

        # Reject empty instrument and feed identifiers.
        if not isinstance(self.instrument, str) or not self.instrument.strip():
            raise ValueError("Instrument must be a non-empty string")

        if not isinstance(self.feed_code, str) or not self.feed_code.strip():
            raise ValueError("Feed code must be a non-empty string")

        # Remove surrounding whitespace from identifiers.
        object.__setattr__(self, "instrument", self.instrument.strip())
        object.__setattr__(self, "feed_code", self.feed_code.strip())

        # Convert supported string values into their corresponding enums.
        object.__setattr__(self, "timeframe", Timeframe(self.timeframe))
        object.__setattr__(self, "quote_type", QuoteType(self.quote_type))

        # Validate and normalize both timestamps to UTC.
        start = self._normalize_timestamp(self.start_time)
        end = self._normalize_timestamp(self.end_time)

        # Reject empty or reversed historical date ranges.
        if start >= end:
            raise ValueError("Start time must be earlier than end time")

        object.__setattr__(self, "start_time", start)
        object.__setattr__(self, "end_time", end)

    @staticmethod
    def _normalize_timestamp(value: datetime) -> datetime:
        """Require a timezone-aware datetime and convert it to UTC."""

        if not isinstance(value, datetime):
            raise TypeError("Timestamp must be a datetime object")

        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamp must be timezone-aware")

        return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ProviderCandle:
    """Represent a standardized candle returned by a market data provider."""

    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
    is_complete: bool

    def __post_init__(self) -> None:
        """Validate candle timestamps, prices, volume, and completeness."""

        # Validate and normalize the opening timestamp to UTC.
        if not isinstance(self.open_time, datetime):
            raise TypeError("Open time must be a datetime object")

        if self.open_time.tzinfo is None or self.open_time.utcoffset() is None:
            raise ValueError("Open time must be timezone-aware")

        object.__setattr__(
            self,
            "open_time",
            self.open_time.astimezone(timezone.utc),
        )

        # Validate all four financial price fields.
        for field_name in ("open", "high", "low", "close"):
            value = getattr(self, field_name)
            self._validate_price(field_name, value)

        # Ensure the OHLC price relationships are logically valid.
        if self.high < max(self.open, self.low, self.close):
            raise ValueError(
                "High must be greater than or equal to open, low, and close"
            )

        if self.low > min(self.open, self.close):
            raise ValueError("Low must be less than or equal to open and close")

        # Validate optional provider-specific volume.
        if self.volume is not None:
            if not isinstance(self.volume, Decimal):
                raise TypeError("Volume must be a Decimal or None")

            if not self.volume.is_finite():
                raise ValueError("Volume must be finite")

            if self.volume < 0:
                raise ValueError("Volume must be nonnegative")

        # Reject non-boolean completeness values.
        if not isinstance(self.is_complete, bool):
            raise TypeError("Is complete must be a boolean")

    @staticmethod
    def _validate_price(field_name: str, value: Decimal) -> None:
        """Require a finite and strictly positive Decimal price."""

        if not isinstance(value, Decimal):
            raise TypeError(f"{field_name} must be a Decimal")

        if not value.is_finite():
            raise ValueError(f"{field_name} must be finite")

        if value <= 0:
            raise ValueError(f"{field_name} must be positive")
