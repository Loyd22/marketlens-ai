"""Pydantic contracts for the read-only market-data query API."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.market_data.contracts import QuoteType, Timeframe


def require_utc_datetime(value: datetime) -> datetime:
    """Reject naive timestamps and normalize aware timestamps to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")

    return value.astimezone(timezone.utc)


def serialize_utc_datetime(value: datetime) -> str:
    """Serialize a UTC timestamp using the ISO 8601 Z suffix."""
    return value.isoformat().replace("+00:00", "Z")


class CandleQueryParams(BaseModel):
    """Validate the three supported historical candle query modes."""

    model_config = ConfigDict(extra="forbid")

    series_id: int = Field(gt=0)
    timeframe: Timeframe
    limit: int = Field(default=200, ge=1, le=5000)

    before: datetime | None = None
    start: datetime | None = None
    end: datetime | None = None

    @field_validator("before", "start", "end")
    @classmethod
    def validate_timestamp(cls, value: datetime | None) -> datetime | None:
        """Normalize optional query boundaries to UTC."""
        if value is None:
            return None

        return require_utc_datetime(value)

    @model_validator(mode="after")
    def validate_query_mode(self) -> Self:
        """Prevent conflicting or incomplete historical query ranges."""

        # Backward pagination cannot be mixed with explicit ranges.
        if self.before is not None and (self.start is not None or self.end is not None):
            raise ValueError("before cannot be combined with start or end")

        # Explicit range requests require both boundaries.
        if (self.start is None) != (self.end is None):
            raise ValueError("start and end must be provided together")

        # Historical ranges use [start, end) semantics.
        if self.start is not None and self.end is not None:
            if self.start >= self.end:
                raise ValueError("start must be earlier than end")

        return self


class SeriesMetadata(BaseModel):
    """Describe the exact financial series represented by the candles."""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(gt=0)
    instrument: str = Field(min_length=1)
    source: str = Field(min_length=1)
    feed: str = Field(min_length=1)
    quote_type: QuoteType
    price_unit: str = Field(min_length=1)


class CandleResponse(BaseModel):
    """Represent one canonical historical candle for API consumers."""

    model_config = ConfigDict(extra="forbid")

    open_time: datetime
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal | None = Field(default=None, ge=0)
    is_complete: bool
    # Tinutukoy ang kasalukuyang stored revision ng candle.
    revision_number: int = Field(
        ge=1,
        strict=True,
    )

    @field_validator("open_time")
    @classmethod
    def validate_open_time(cls, value: datetime) -> datetime:
        """Require an aware candle opening timestamp in UTC."""
        return require_utc_datetime(value)

    @model_validator(mode="after")
    def validate_ohlc(self) -> Self:
        """Ensure prices satisfy basic candle relationships."""
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be the highest candle price")

        if self.low > min(self.open, self.close):
            raise ValueError("low must be the lowest candle price")

        return self

    @field_serializer(
        "open",
        "high",
        "low",
        "close",
        "volume",
        when_used="json",
    )
    def serialize_decimal(self, value: Decimal | None) -> str | None:
        """Preserve decimal precision when serializing financial values."""
        return str(value) if value is not None else None

    @field_serializer("open_time", when_used="json")
    def serialize_open_time(self, value: datetime) -> str:
        """Serialize the opening timestamp using UTC Z notation."""
        return serialize_utc_datetime(value)


class PaginationMetadata(BaseModel):
    """Describe whether older historical candles may be requested."""

    model_config = ConfigDict(extra="forbid")

    has_more: bool
    next_before: datetime | None = None

    @field_validator("next_before")
    @classmethod
    def validate_cursor(cls, value: datetime | None) -> datetime | None:
        """Normalize the optional exclusive pagination cursor."""
        return require_utc_datetime(value) if value is not None else None

    @model_validator(mode="after")
    def validate_pagination(self) -> Self:
        """Require a cursor when additional historical pages exist."""
        if self.has_more and self.next_before is None:
            raise ValueError("next_before is required when has_more is true")

        if not self.has_more and self.next_before is not None:
            raise ValueError("next_before must be null when has_more is false")

        return self

    @field_serializer("next_before", when_used="json")
    def serialize_cursor(self, value: datetime | None) -> str | None:
        """Serialize pagination boundaries as UTC timestamps."""
        return serialize_utc_datetime(value) if value is not None else None


class HistoricalDataMetadata(BaseModel):
    """Describe the historical nature and known coverage of the data."""

    model_config = ConfigDict(extra="forbid")

    data_mode: Literal["historical"] = "historical"
    latest_available_open_time: datetime | None = None
    coverage_status: Literal["unverified"] = "unverified"

    @field_validator("latest_available_open_time")
    @classmethod
    def validate_latest_time(cls, value: datetime | None) -> datetime | None:
        """Normalize the latest available candle opening timestamp."""
        return require_utc_datetime(value) if value is not None else None

    @field_serializer("latest_available_open_time", when_used="json")
    def serialize_latest_time(self, value: datetime | None) -> str | None:
        """Serialize the latest known timestamp using UTC Z notation."""
        return serialize_utc_datetime(value) if value is not None else None


class CandlePageResponse(BaseModel):
    """Return financial identity, candles, pagination, and metadata."""

    model_config = ConfigDict(extra="forbid")

    series: SeriesMetadata
    timeframe: Timeframe
    candles: list[CandleResponse]
    pagination: PaginationMetadata
    metadata: HistoricalDataMetadata
