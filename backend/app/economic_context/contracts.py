"""Internal contracts para sa economic context module."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum

from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)

# ============================================================
# Enumerations
# ============================================================


class EconomicCountry(StrEnum):
    """Tinutukoy ang supported economic countries."""

    US = "US"


class EconomicEventType(StrEnum):
    """Tinutukoy ang supported economic release events."""

    CPI_RELEASE = "cpi_release"
    NFP_RELEASE = "nfp_release"
    FED_RATE_DECISION = "fed_rate_decision"
    FOMC_STATEMENT = "fomc_statement"


class EconomicIndicator(StrEnum):
    """Tinutukoy ang supported numerical economic indicators."""

    CPI_MOM = "cpi_mom"
    CPI_YOY = "cpi_yoy"

    CORE_CPI_MOM = "core_cpi_mom"
    CORE_CPI_YOY = "core_cpi_yoy"

    NFP_CHANGE = "nfp_change"

    FED_RATE_LOWER = "fed_rate_lower"
    FED_RATE_UPPER = "fed_rate_upper"


class EconomicUnit(StrEnum):
    """Tinutukoy ang standardized economic measurement units."""

    PERCENT = "percent"
    JOBS = "jobs"


class EconomicValueType(StrEnum):
    """Tinutukoy kung actual, forecast o previous ang value."""

    ACTUAL = "actual"
    FORECAST = "forecast"
    PREVIOUS = "previous"


class EconomicEventStatus(StrEnum):
    """Tinutukoy ang kasalukuyang estado ng economic event."""

    SCHEDULED = "scheduled"
    RELEASED = "released"
    POSTPONED = "postponed"
    CANCELLED = "cancelled"


class EconomicNewsCategory(StrEnum):
    """Tinutukoy ang category ng economic news."""

    INFLATION = "inflation"
    EMPLOYMENT = "employment"
    MONETARY_POLICY = "monetary_policy"
    GOLD = "gold"
    OTHER = "other"


class TimestampPrecision(StrEnum):
    """Tinutukoy kung gaano ka-precise ang source timestamp."""

    SECOND = "second"
    MINUTE = "minute"
    DATE_ONLY = "date_only"
    UNKNOWN = "unknown"


# ============================================================
# Basic contract validation
# ============================================================


def _require_text(value: str, field_name: str) -> str:
    """Sinisigurong hindi blank ang required text field."""

    if not isinstance(value, str) or not value.strip():
        raise InvalidEconomicContractError(f"{field_name} must be a non-empty string")

    return value.strip()


def _normalize_utc(value: datetime) -> datetime:
    """Vina-validate at kino-convert ang datetime sa UTC."""

    if not isinstance(value, datetime):
        raise InvalidEconomicContractError("Timestamp must be a datetime")

    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidEconomicContractError("Timestamp must be timezone-aware")

    return value.astimezone(timezone.utc)


def _validate_reference_date(value: date) -> None:
    """Sinisigurong date lamang ang reference period."""

    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidEconomicContractError("Reference period must be a date")


def get_indicator_unit(
    indicator: EconomicIndicator,
) -> EconomicUnit:
    """Ibinabalik ang tamang unit ng economic indicator."""

    if not isinstance(indicator, EconomicIndicator):
        raise InvalidEconomicContractError("Unsupported economic indicator")

    if indicator == EconomicIndicator.NFP_CHANGE:
        return EconomicUnit.JOBS

    return EconomicUnit.PERCENT


# ============================================================
# Timestamp and provenance contracts
# ============================================================


@dataclass(frozen=True, slots=True)
class EconomicTimestamp:
    """Pinapanatili ang timestamp at tunay nitong precision."""

    value: datetime | date | None = None
    precision: TimestampPrecision = TimestampPrecision.UNKNOWN

    def __post_init__(self) -> None:
        """Vina-validate ang value ayon sa timestamp precision."""

        if not isinstance(self.precision, TimestampPrecision):
            raise InvalidEconomicContractError("Invalid timestamp precision")

        if self.precision == TimestampPrecision.UNKNOWN:
            if self.value is not None:
                raise InvalidEconomicContractError(
                    "Unknown timestamp must have no value"
                )
            return

        if self.precision == TimestampPrecision.DATE_ONLY:
            _validate_reference_date(self.value)
            return

        timestamp = _normalize_utc(self.value)

        if self.precision == TimestampPrecision.MINUTE:
            if timestamp.second != 0 or timestamp.microsecond != 0:
                raise InvalidEconomicContractError(
                    "Minute precision cannot contain seconds"
                )

        if self.precision == TimestampPrecision.SECOND:
            if timestamp.microsecond != 0:
                raise InvalidEconomicContractError(
                    "Second precision cannot contain microseconds"
                )

        object.__setattr__(self, "value", timestamp)


@dataclass(frozen=True, slots=True)
class EconomicProvenance:
    """Naglalaman ng source at retrieval information."""

    provider_code: str
    publisher: str
    retrieved_at: datetime

    external_id: str | None = None
    source_url: str | None = None
    source_version: str | None = None

    published_at: EconomicTimestamp = field(default_factory=EconomicTimestamp)

    provider_seen_at: datetime | None = None

    def __post_init__(self) -> None:
        """Vina-validate ang pangunahing source information."""

        for name in ("provider_code", "publisher"):
            object.__setattr__(
                self,
                name,
                _require_text(getattr(self, name), name),
            )

        for name in (
            "external_id",
            "source_url",
            "source_version",
        ):
            value = getattr(self, name)

            if value is not None:
                object.__setattr__(
                    self,
                    name,
                    _require_text(value, name),
                )

        object.__setattr__(
            self,
            "retrieved_at",
            _normalize_utc(self.retrieved_at),
        )

        if not isinstance(self.published_at, EconomicTimestamp):
            raise InvalidEconomicContractError("Invalid publication timestamp")

        if self.provider_seen_at is not None:
            object.__setattr__(
                self,
                "provider_seen_at",
                _normalize_utc(self.provider_seen_at),
            )


# ============================================================
# Economic events
# ============================================================


@dataclass(frozen=True, slots=True)
class EconomicEvent:
    """Kumakatawan sa isang economic release o announcement."""

    event_key: str
    event_type: EconomicEventType
    country: EconomicCountry
    title: str
    status: EconomicEventStatus
    provenance: EconomicProvenance

    reference_period: date | None = None

    scheduled_at: EconomicTimestamp = field(default_factory=EconomicTimestamp)

    released_at: EconomicTimestamp = field(default_factory=EconomicTimestamp)

    def __post_init__(self) -> None:
        """Vina-validate ang event identity at basic fields."""

        object.__setattr__(
            self,
            "event_key",
            _require_text(self.event_key, "event_key"),
        )

        object.__setattr__(
            self,
            "title",
            _require_text(self.title, "title"),
        )

        if not isinstance(self.event_type, EconomicEventType):
            raise InvalidEconomicContractError("Invalid economic event type")

        if not isinstance(self.country, EconomicCountry):
            raise InvalidEconomicContractError("Unsupported economic country")

        if not isinstance(self.status, EconomicEventStatus):
            raise InvalidEconomicContractError("Invalid economic event status")

        if not isinstance(self.provenance, EconomicProvenance):
            raise InvalidEconomicContractError("Invalid economic event provenance")

        for timestamp in (self.scheduled_at, self.released_at):
            if not isinstance(timestamp, EconomicTimestamp):
                raise InvalidEconomicContractError("Invalid event timestamp")

        if self.reference_period is not None:
            _validate_reference_date(self.reference_period)

        monthly_event_types = {
            EconomicEventType.CPI_RELEASE,
            EconomicEventType.NFP_RELEASE,
        }

        if self.event_type in monthly_event_types:
            if self.reference_period is None or self.reference_period.day != 1:
                raise InvalidEconomicContractError(
                    "Monthly events require a month-start date"
                )


# ============================================================
# Economic observations
# ============================================================


@dataclass(frozen=True, slots=True)
class EconomicObservation:
    """Kumakatawan sa isang sourced economic numerical value."""

    event_key: str
    indicator: EconomicIndicator
    value_type: EconomicValueType
    value: Decimal
    reference_period: date | None
    provenance: EconomicProvenance

    def __post_init__(self) -> None:
        """Vina-validate ang numerical economic observation."""

        object.__setattr__(
            self,
            "event_key",
            _require_text(self.event_key, "event_key"),
        )

        if not isinstance(self.indicator, EconomicIndicator):
            raise InvalidEconomicContractError("Invalid economic indicator")

        if not isinstance(self.value_type, EconomicValueType):
            raise InvalidEconomicContractError("Invalid economic value type")

        if not isinstance(self.value, Decimal) or not self.value.is_finite():
            raise InvalidEconomicContractError(
                "Economic value must be a finite Decimal"
            )

        if not isinstance(self.provenance, EconomicProvenance):
            raise InvalidEconomicContractError(
                "Invalid economic observation provenance"
            )

        if self.reference_period is not None:
            _validate_reference_date(self.reference_period)

        fed_rate_indicators = {
            EconomicIndicator.FED_RATE_LOWER,
            EconomicIndicator.FED_RATE_UPPER,
        }

        if self.indicator not in fed_rate_indicators:
            if self.reference_period is None or self.reference_period.day != 1:
                raise InvalidEconomicContractError(
                    "Monthly observations require a month-start date"
                )

        if self.indicator == EconomicIndicator.NFP_CHANGE:
            if self.value != self.value.to_integral_value():
                raise InvalidEconomicContractError(
                    "NFP change must be expressed in whole jobs"
                )

    @property
    def unit(self) -> EconomicUnit:
        """Ibinabalik ang unit batay sa indicator."""

        return get_indicator_unit(self.indicator)


# ============================================================
# Economic news
# ============================================================


@dataclass(frozen=True, slots=True)
class EconomicNewsArticle:
    """Kumakatawan sa economic news o official announcement."""

    headline: str
    category: EconomicNewsCategory
    provenance: EconomicProvenance

    description: str | None = None

    def __post_init__(self) -> None:
        """Vina-validate ang pangunahing news information."""

        object.__setattr__(
            self,
            "headline",
            _require_text(self.headline, "headline"),
        )

        if not isinstance(self.category, EconomicNewsCategory):
            raise InvalidEconomicContractError("Invalid economic news category")

        if not isinstance(self.provenance, EconomicProvenance):
            raise InvalidEconomicContractError("Invalid news provenance")

        if self.provenance.source_url is None:
            raise InvalidEconomicContractError("News must have a source URL")
