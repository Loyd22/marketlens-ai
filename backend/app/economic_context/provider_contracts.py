"""Shared contracts for external economic data providers."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.economic_context.contracts import (
    EconomicEvent,
    EconomicNewsArticle,
    EconomicObservation,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)


class EconomicProviderCapability(StrEnum):
    """Tinutukoy ang supported capability ng provider."""

    CALENDAR = "calendar"
    OBSERVATIONS = "observations"
    NEWS = "news"


class ProviderCoverage(StrEnum):
    """Tinutukoy kung complete o partial ang provider coverage."""

    COMPLETE = "complete"
    PARTIAL = "partial"


def validate_provider_code(code: str) -> str:
    """Tiyaking valid ang provider identity code."""

    if (
        not isinstance(code, str)
        or not 1 <= len(code) <= 50
        or re.fullmatch(
            r"[a-z][a-z0-9_]*",
            code,
        )
        is None
    ):
        raise InvalidEconomicContractError("Invalid economic provider code.")

    return code


def _validate_record_key(
    key: str,
    field_name: str,
) -> str:
    """Tiyaking valid ang identity key ng provider record."""

    if not isinstance(key, str):
        raise InvalidEconomicContractError(f"{field_name} must be a string.")

    normalized = key.strip()

    if not normalized or len(normalized) > 128:
        raise InvalidEconomicContractError(
            f"{field_name} must contain 1 to 128 characters."
        )

    return normalized


@dataclass(frozen=True, slots=True)
class EconomicProviderRequest:
    """Standard request para sa isang provider capability."""

    capability: EconomicProviderCapability
    requested_start: datetime
    requested_end: datetime

    def __post_init__(self) -> None:
        """I-validate at i-normalize ang request date range."""

        if not isinstance(
            self.capability,
            EconomicProviderCapability,
        ):
            raise InvalidEconomicContractError("Invalid economic provider capability.")

        for name in (
            "requested_start",
            "requested_end",
        ):
            value = getattr(self, name)

            if not isinstance(value, datetime) or value.utcoffset() is None:
                raise InvalidEconomicContractError(
                    f"{name} must be a timezone-aware datetime."
                )

            object.__setattr__(
                self,
                name,
                value.astimezone(UTC),
            )

        if self.requested_start >= self.requested_end:
            raise InvalidEconomicContractError(
                "Provider request start must be before end."
            )


@dataclass(frozen=True, slots=True)
class ProviderEventRecord:
    """Economic event kasama ang stable version identity."""

    data: EconomicEvent
    version_key: str

    def __post_init__(self) -> None:
        """I-validate ang event at version key nito."""

        if not isinstance(self.data, EconomicEvent):
            raise InvalidEconomicContractError("Invalid provider event record.")

        object.__setattr__(
            self,
            "version_key",
            _validate_record_key(
                self.version_key,
                "Event version key",
            ),
        )


@dataclass(frozen=True, slots=True)
class ProviderObservationRecord:
    """Economic observation kasama ang version identity."""

    data: EconomicObservation
    version_key: str

    def __post_init__(self) -> None:
        """I-validate ang observation at version key nito."""

        if not isinstance(
            self.data,
            EconomicObservation,
        ):
            raise InvalidEconomicContractError("Invalid provider observation record.")

        object.__setattr__(
            self,
            "version_key",
            _validate_record_key(
                self.version_key,
                "Observation version key",
            ),
        )


@dataclass(frozen=True, slots=True)
class ProviderNewsRecord:
    """Economic news article kasama ang stable article identity."""

    data: EconomicNewsArticle
    article_key: str

    def __post_init__(self) -> None:
        """I-validate ang article at unique key nito."""

        if not isinstance(
            self.data,
            EconomicNewsArticle,
        ):
            raise InvalidEconomicContractError("Invalid provider news record.")

        object.__setattr__(
            self,
            "article_key",
            _validate_record_key(
                self.article_key,
                "News article key",
            ),
        )


@dataclass(frozen=True, slots=True)
class EconomicProviderBatch:
    """Standard collection ng normalized provider results."""

    provider_code: str
    request: EconomicProviderRequest
    coverage: ProviderCoverage

    events: tuple[ProviderEventRecord, ...] = ()
    observations: tuple[ProviderObservationRecord, ...] = ()
    articles: tuple[ProviderNewsRecord, ...] = ()

    rejected_count: int = 0
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Tiyaking consistent at valid ang provider results."""

        validate_provider_code(self.provider_code)

        if not isinstance(
            self.request,
            EconomicProviderRequest,
        ):
            raise InvalidEconomicContractError("Invalid provider batch request.")

        if not isinstance(
            self.coverage,
            ProviderCoverage,
        ):
            raise InvalidEconomicContractError("Invalid provider coverage status.")

        groups = (
            (self.events, ProviderEventRecord),
            (
                self.observations,
                ProviderObservationRecord,
            ),
            (self.articles, ProviderNewsRecord),
        )

        for records, record_type in groups:
            if not isinstance(records, tuple) or any(
                not isinstance(record, record_type) for record in records
            ):
                raise InvalidEconomicContractError(
                    "Provider batch contains invalid records."
                )

        # Tiyaking galing sa parehong provider ang lahat ng records.
        for record in (
            *self.events,
            *self.observations,
            *self.articles,
        ):
            if record.data.provenance.provider_code != self.provider_code:
                raise InvalidEconomicContractError(
                    "Provider batch contains mismatched source provenance."
                )

        if type(self.rejected_count) is not int or self.rejected_count < 0:
            raise InvalidEconomicContractError(
                "Rejected count must be a nonnegative integer."
            )

        if not isinstance(self.warnings, tuple) or any(
            not isinstance(warning, str) or not warning.strip()
            for warning in self.warnings
        ):
            raise InvalidEconomicContractError("Invalid provider batch warnings.")

        if self.coverage == ProviderCoverage.COMPLETE and self.rejected_count > 0:
            raise InvalidEconomicContractError(
                "Complete provider coverage cannot contain rejected records."
            )

        if self.coverage == ProviderCoverage.PARTIAL and not self.warnings:
            raise InvalidEconomicContractError(
                "Partial coverage requires an explanation."
            )

        self._validate_capability_records()

    def _validate_capability_records(self) -> None:
        """Tiyaking tama ang records para sa requested capability."""

        capability = self.request.capability

        if capability == EconomicProviderCapability.CALENDAR:
            if self.observations or self.articles:
                raise InvalidEconomicContractError(
                    "Calendar batches may contain only events."
                )

        elif capability == EconomicProviderCapability.OBSERVATIONS:
            if self.articles:
                raise InvalidEconomicContractError(
                    "Observation batches cannot contain news articles."
                )

        elif capability == EconomicProviderCapability.NEWS:
            if self.events or self.observations:
                raise InvalidEconomicContractError(
                    "News batches may contain only articles."
                )

    @property
    def record_count(self) -> int:
        """Kunin ang bilang ng normalized valid records."""

        return len(self.events) + len(self.observations) + len(self.articles)

    @property
    def candidate_count(self) -> int:
        """Kunin ang bilang ng known normalized candidates."""

        return self.record_count + self.rejected_count
