"""Public API contracts for economic context queries."""

import re
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated, Generic, Literal, Self, TypeVar
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    model_validator,
)

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicNewsCategory,
    EconomicUnit,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.schemas.market_data_query import (
    require_utc_datetime,
    serialize_utc_datetime,
)

MAX_DATABASE_ID = 9_223_372_036_854_775_807

MAX_ECONOMIC_WINDOW_DAYS = 366

DEFAULT_PAGE_SIZE = 50

MAX_PAGE_SIZE = 100

MAX_PAGE_OFFSET = 10_000

US_EASTERN = ZoneInfo("America/New_York")


# ============================================================
# Shared validation and field types
# ============================================================


def _parse_calendar_date(value: object) -> date:
    """Tumatanggap lamang ng tunay na calendar date."""

    if isinstance(value, datetime):
        raise ValueError("Expected a calendar date, not a datetime.")

    if isinstance(value, date):
        return value

    if isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}",
        value,
    ):
        return date.fromisoformat(value)

    raise ValueError("Expected a date in YYYY-MM-DD format.")


def _parse_timestamp(value: object) -> datetime:
    """Tumatanggap ng datetime o ISO 8601 timestamp."""

    if isinstance(value, datetime):
        return value

    if isinstance(value, str) and "T" in value:
        return datetime.fromisoformat(value)

    raise ValueError("Expected an ISO 8601 timestamp.")


def _parse_query_integer(value: object) -> int:
    """Pigilan ang boolean at fractional pagination values."""

    if type(value) is int:
        return value

    if isinstance(value, str) and re.fullmatch(
        r"[0-9]+",
        value,
    ):
        return int(value)

    raise ValueError("Expected a nonnegative integer.")


def _serialize_decimal(value: Decimal) -> str:
    """I-preserve ang exact economic numerical value."""

    return format(value, "f")


CalendarDate = Annotated[
    date,
    BeforeValidator(_parse_calendar_date),
]


UtcTimestamp = Annotated[
    datetime,
    BeforeValidator(_parse_timestamp),
    AfterValidator(require_utc_datetime),
    PlainSerializer(
        serialize_utc_datetime,
        return_type=str,
        when_used="json",
    ),
]


DatabaseId = Annotated[
    int,
    Field(
        strict=True,
        ge=1,
        le=MAX_DATABASE_ID,
    ),
]


ProviderCode = Annotated[
    str,
    Field(
        min_length=1,
        max_length=50,
        pattern=r"^[a-z][a-z0-9_]*$",
    ),
]


EconomicDecimal = Annotated[
    Decimal,
    Field(allow_inf_nan=False),
    PlainSerializer(
        _serialize_decimal,
        return_type=str,
        when_used="json",
    ),
]


ContentHash = Annotated[
    str,
    Field(pattern=r"^[0-9a-f]{64}$"),
]


# ============================================================
# Base schemas
# ============================================================


class EconomicRequestSchema(BaseModel):
    """Base validation para sa incoming API requests."""

    model_config = ConfigDict(
        extra="forbid",
    )


class EconomicResponseSchema(BaseModel):
    """Base validation para sa outgoing API responses."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
    )


# ============================================================
# Query request schemas
# ============================================================


class EconomicPaginationQuery(EconomicRequestSchema):
    """Nagva-validate ng bounded pagination."""

    limit: Annotated[
        int,
        BeforeValidator(_parse_query_integer),
        Field(
            ge=1,
            le=MAX_PAGE_SIZE,
        ),
    ] = DEFAULT_PAGE_SIZE

    offset: Annotated[
        int,
        BeforeValidator(_parse_query_integer),
        Field(
            ge=0,
            le=MAX_PAGE_OFFSET,
        ),
    ] = 0


class EconomicProviderQuery(EconomicRequestSchema):
    """Optional na provider filter."""

    provider_code: ProviderCode | None = None


class EconomicDateRangeQuery(EconomicPaginationQuery):
    """Nagva-validate ng economic calendar date range."""

    start_date: CalendarDate

    end_date: CalendarDate

    provider_code: ProviderCode | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        """Tiyaking tama at bounded ang requested range."""

        if self.start_date >= self.end_date:
            raise ValueError("start_date must be earlier than end_date.")

        duration = (self.end_date - self.start_date).days

        if duration > MAX_ECONOMIC_WINDOW_DAYS:
            raise ValueError("Economic query cannot exceed 366 days.")

        return self

    def to_utc_bounds(
        self,
    ) -> tuple[datetime, datetime]:
        """I-convert ang US Eastern date boundaries sa UTC."""

        start = datetime.combine(
            self.start_date,
            time.min,
            tzinfo=US_EASTERN,
        )

        end = datetime.combine(
            self.end_date,
            time.min,
            tzinfo=US_EASTERN,
        )

        return (
            start.astimezone(UTC),
            end.astimezone(UTC),
        )


class EconomicEventsQuery(EconomicDateRangeQuery):
    """Naglalaman ng economic event filters."""

    event_type: EconomicEventType | None = None

    status: EconomicEventStatus | None = None


class EconomicNewsQuery(EconomicDateRangeQuery):
    """Naglalaman ng economic news filters."""

    category: EconomicNewsCategory | None = None


class EconomicEventVersionsQuery(EconomicPaginationQuery):
    """Nagva-validate ng event version history filters."""

    provider_code: ProviderCode | None = None


# ============================================================
# Timestamp and provenance responses
# ============================================================


class EconomicTimestampResponse(EconomicResponseSchema):
    """Pinapanatili ang tunay na source timestamp precision."""

    at: UtcTimestamp | None = None

    date: CalendarDate | None = None

    precision: TimestampPrecision

    @model_validator(mode="after")
    def validate_precision(self) -> Self:
        """Tiyaking walang fabricated timestamp information."""

        if self.precision == TimestampPrecision.UNKNOWN:
            if self.at is not None or self.date is not None:
                raise ValueError("Unknown timestamp must not contain a value.")

            return self

        if self.precision == TimestampPrecision.DATE_ONLY:
            if self.at is not None or self.date is None:
                raise ValueError("Date-only timestamp requires only a date.")

            return self

        if self.at is None or self.date is not None:
            raise ValueError("Precise timestamp requires only a datetime.")

        if self.at.microsecond != 0:
            raise ValueError("Timestamp cannot contain microseconds.")

        if self.precision == TimestampPrecision.MINUTE and self.at.second != 0:
            raise ValueError("Minute precision cannot contain seconds.")

        return self


class EconomicProvenanceResponse(EconomicResponseSchema):
    """Naglalaman ng source at retrieval evidence."""

    provider_code: ProviderCode

    publisher: str = Field(min_length=1)

    source_url: str | None = None

    external_id: str | None = None

    source_version: str | None = None

    published: EconomicTimestampResponse

    provider_seen_at: UtcTimestamp | None = None

    retrieved_at: UtcTimestamp

    import_attempt_id: DatabaseId

    content_hash: ContentHash


# ============================================================
# Economic event responses
# ============================================================


class EconomicEventIdentityResponse(EconomicResponseSchema):
    """Naglalaman ng stable economic event identity."""

    event_id: DatabaseId

    event_key: str = Field(min_length=1)

    event_type: EconomicEventType

    country: EconomicCountry

    reference_period: CalendarDate | None = None


class EconomicEventVersionResponse(EconomicEventIdentityResponse):
    """Kumakatawan sa isang stored economic event version."""

    version_id: DatabaseId

    version_key: str = Field(min_length=1)

    title: str = Field(min_length=1)

    status: EconomicEventStatus

    scheduled: EconomicTimestampResponse

    released: EconomicTimestampResponse

    provenance: EconomicProvenanceResponse


# ============================================================
# Economic observation responses
# ============================================================


class EconomicObservationVersionResponse(EconomicResponseSchema):
    """Kumakatawan sa isang stored numerical observation."""

    observation_id: DatabaseId

    version_id: DatabaseId

    event_id: DatabaseId

    version_key: str = Field(min_length=1)

    indicator: EconomicIndicator

    value_type: EconomicValueType

    value: EconomicDecimal

    unit: EconomicUnit

    reference_period: CalendarDate | None = None

    provenance: EconomicProvenanceResponse


class EconomicObservationGroupResponse(EconomicResponseSchema):
    """Pinagsasama ang available values ng isang indicator."""

    event_id: DatabaseId

    provider_code: ProviderCode

    indicator: EconomicIndicator

    unit: EconomicUnit

    reference_period: CalendarDate | None = None

    actual: EconomicObservationVersionResponse | None = None

    forecast: EconomicObservationVersionResponse | None = None

    previous: EconomicObservationVersionResponse | None = None

    @model_validator(mode="after")
    def validate_observations(self) -> Self:
        """Pigilan ang paghahalo ng magkaibang observations."""

        for value_type in (
            EconomicValueType.ACTUAL,
            EconomicValueType.FORECAST,
            EconomicValueType.PREVIOUS,
        ):
            observation = getattr(
                self,
                value_type.value,
            )

            if observation is None:
                continue

            if (
                observation.event_id != self.event_id
                or observation.indicator != self.indicator
                or observation.unit != self.unit
                or observation.value_type != value_type
                or observation.reference_period != self.reference_period
                or observation.provenance.provider_code != self.provider_code
            ):
                raise ValueError("Observation does not match its group.")

        return self


class EconomicEventDetailResponse(EconomicEventIdentityResponse):
    """Naglalaman ng event details at available observations."""

    snapshot_at: UtcTimestamp

    versions: list[EconomicEventVersionResponse]

    observations: list[EconomicObservationGroupResponse]


# ============================================================
# Economic news responses
# ============================================================


class EconomicNewsArticleResponse(EconomicResponseSchema):
    """Naglalaman ng stored official news metadata."""

    article_id: DatabaseId

    article_key: str = Field(min_length=1)

    headline: str = Field(min_length=1)

    description: str | None = None

    category: EconomicNewsCategory

    provenance: EconomicProvenanceResponse


# ============================================================
# Source availability and freshness responses
# ============================================================


class EconomicSourceFreshnessResponse(EconomicResponseSchema):
    """Naglalaman ng latest retrieval history ng capability."""

    capability: EconomicProviderCapability

    last_attempt_at: UtcTimestamp | None = None

    last_attempt_status: (
        Literal[
            "running",
            "completed",
            "partial",
            "failed",
        ]
        | None
    ) = None

    last_attempt_failure_code: str | None = None

    last_result_at: UtcTimestamp | None = None

    last_result_status: (
        Literal[
            "completed",
            "partial",
        ]
        | None
    ) = None


class EconomicSourceResponse(EconomicResponseSchema):
    """Kumakatawan sa configuration at provider availability."""

    provider_code: ProviderCode

    name: str = Field(min_length=1)

    website_url: str | None = None

    configured: bool

    registered: bool

    database_active: bool | None

    available: bool

    capabilities: list[EconomicProviderCapability]

    freshness: list[EconomicSourceFreshnessResponse]

    @model_validator(mode="after")
    def validate_availability(self) -> Self:
        """Tiyaking consistent ang provider availability."""

        if self.registered != (self.database_active is not None):
            raise ValueError("Invalid source registration state.")

        expected = self.configured and self.registered and self.database_active is True

        if self.available != expected:
            raise ValueError("Invalid source availability state.")

        return self


class EconomicSourcesResponse(EconomicResponseSchema):
    """Naglalaman ng provider availability snapshot."""

    snapshot_at: UtcTimestamp

    sources: list[EconomicSourceResponse]


# ============================================================
# Paginated responses
# ============================================================


class EconomicPaginationResponse(EconomicResponseSchema):
    """Naglalaman ng pagination metadata."""

    limit: int = Field(
        ge=1,
        le=MAX_PAGE_SIZE,
    )

    offset: int = Field(
        ge=0,
        le=MAX_PAGE_OFFSET,
    )

    has_more: bool


T = TypeVar("T")


class EconomicPageResponse(
    EconomicResponseSchema,
    Generic[T],
):
    """Reusable na paginated economic response."""

    snapshot_at: UtcTimestamp

    pagination: EconomicPaginationResponse

    items: list[T] = Field(
        max_length=MAX_PAGE_SIZE,
    )

    @model_validator(mode="after")
    def validate_page_size(self) -> Self:
        """Tiyaking hindi lumampas sa requested page limit."""

        if len(self.items) > self.pagination.limit:
            raise ValueError("Response exceeds its page limit.")

        return self


EconomicEventsResponse = EconomicPageResponse[EconomicEventVersionResponse]

EconomicEventVersionsResponse = EconomicPageResponse[EconomicEventVersionResponse]

EconomicObservationVersionsResponse = EconomicPageResponse[
    EconomicObservationVersionResponse
]

EconomicNewsResponse = EconomicPageResponse[EconomicNewsArticleResponse]
