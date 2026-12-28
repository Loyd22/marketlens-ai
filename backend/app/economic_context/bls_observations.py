"""External observation adapter para sa BLS CPI at NFP releases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.economic_context.bls_archive import (
    BLS_CPI_ARCHIVE_URL,
    BLS_NFP_ARCHIVE_URL,
    BlsArchiveIndex,
    parse_bls_archive_index,
)
from app.economic_context.bls_calendar import (
    BLS_PROVIDER_CODE,
    BLS_TIMEZONE,
)
from app.economic_context.bls_release_parser import (
    BlsReleaseMetadata,
    ParsedBlsRelease,
    parse_bls_release,
    read_bls_release_metadata,
)
from app.economic_context.contracts import (
    EconomicEventType,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
    ProviderEventRecord,
    ProviderObservationRecord,
)

BLS_CURRENT_CPI_URL = "https://www.bls.gov/news.release/cpi.nr0.htm"

BLS_CURRENT_NFP_URL = "https://www.bls.gov/news.release/empsit.nr0.htm"

BLS_CURRENT_NFP_TABLE_URL = "https://www.bls.gov/news.release/empsit.b.htm"

MAX_OBSERVATION_WINDOW = timedelta(days=366)

MAX_ARCHIVE_DOWNLOADS = 32

VISIBLE_GAP_WARNING_DAYS = 45


@dataclass(frozen=True, slots=True)
class _ReleaseDefinition:
    """Naglalaman ng current at historical release source URLs."""

    event_type: EconomicEventType
    archive_url: str
    current_url: str


@dataclass(frozen=True, slots=True)
class _ReleaseSourcePlan:
    """Naglalaman ng discovered documents para sa isang release type."""

    definition: _ReleaseDefinition
    archive: BlsArchiveIndex
    current_response: EconomicHttpResponse
    current_metadata: BlsReleaseMetadata


RELEASE_DEFINITIONS = (
    _ReleaseDefinition(
        event_type=EconomicEventType.CPI_RELEASE,
        archive_url=BLS_CPI_ARCHIVE_URL,
        current_url=BLS_CURRENT_CPI_URL,
    ),
    _ReleaseDefinition(
        event_type=EconomicEventType.NFP_RELEASE,
        archive_url=BLS_NFP_ARCHIVE_URL,
        current_url=BLS_CURRENT_NFP_URL,
    ),
)


def _within_window(
    value: datetime,
    request: EconomicProviderRequest,
) -> bool:
    """Sinusuri kung kasama ang publication sa requested window."""

    return request.requested_start <= value < request.requested_end


def _local_date_bounds(
    request: EconomicProviderRequest,
) -> tuple[date, date]:
    """Kino-convert ang UTC request boundaries sa BLS local dates."""

    start = request.requested_start.astimezone(BLS_TIMEZONE).date()

    last_included_time = request.requested_end - timedelta(microseconds=1)

    end = last_included_time.astimezone(BLS_TIMEZONE).date()

    return start, end


def _release_publication_time(
    parsed: ParsedBlsRelease,
) -> datetime:
    """Kinukuha ang validated official publication timestamp."""

    published_at = parsed.event.data.provenance.published_at.value

    if not isinstance(published_at, datetime):
        raise InvalidEconomicProviderResponseError(
            "BLS release has no exact publication timestamp"
        )

    return published_at


def _coverage_warnings(
    plan: _ReleaseSourcePlan,
    request: EconomicProviderRequest,
) -> list[str]:
    """Sinusuri ang visible archive coverage at possible gaps."""

    start_date, end_date = _local_date_bounds(request)

    current_date = plan.current_metadata.published_at.astimezone(BLS_TIMEZONE).date()

    visible_dates = sorted(
        {
            current_date,
            *(entry.release_date for entry in plan.archive.entries),
        }
    )

    event_type = plan.definition.event_type.value

    warnings: list[str] = []

    if start_date < visible_dates[0] or end_date > visible_dates[-1]:
        warnings.append(
            f"{event_type}: requested period exceeds visible HTML release boundaries"
        )

    for pdf_date in plan.archive.pdf_only_dates:
        if start_date <= pdf_date <= end_date and pdf_date != current_date:
            warnings.append(
                f"{event_type}: PDF-only archive "
                f"on {pdf_date.isoformat()} is unsupported"
            )

    for previous, current in zip(
        visible_dates,
        visible_dates[1:],
    ):
        gap_days = (current - previous).days

        overlaps_request = previous < end_date and current > start_date

        if gap_days > VISIBLE_GAP_WARNING_DAYS and overlaps_request:
            warnings.append(
                f"{event_type}: possible archive coverage "
                f"gap between {previous.isoformat()} "
                f"and {current.isoformat()}"
            )

    return warnings


class BlsObservationAdapter:
    """Kinukuha ang current at historical economic observations."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Tumatanggap ng shared economic HTTP transport."""

        self._transport = transport

    @property
    def code(self) -> str:
        """Ibinabalik ang permanent provider code."""

        return BLS_PROVIDER_CODE

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibinabalik ang supported observation capability."""

        return frozenset({EconomicProviderCapability.OBSERVATIONS})

    def _discover_sources(
        self,
        definition: _ReleaseDefinition,
    ) -> _ReleaseSourcePlan:
        """Dinidiskubre ang archive at latest publication."""

        archive_response = self._transport.get(definition.archive_url)

        archive = parse_bls_archive_index(
            archive_response,
            definition.event_type,
        )

        current_response = self._transport.get(definition.current_url)

        current_metadata = read_bls_release_metadata(
            current_response,
            definition.event_type,
        )

        return _ReleaseSourcePlan(
            definition=definition,
            archive=archive,
            current_response=current_response,
            current_metadata=current_metadata,
        )

    def _parse_current_release(
        self,
        plan: _ReleaseSourcePlan,
    ) -> ParsedBlsRelease:
        """Kinukuha ang latest release kasama ang separate NFP table."""

        if plan.definition.event_type == EconomicEventType.CPI_RELEASE:
            return parse_bls_release(
                plan.current_response,
                plan.definition.event_type,
            )

        table_response = self._transport.get(BLS_CURRENT_NFP_TABLE_URL)

        # Muling binabasa ang release para makita kung
        # nagbago ang document habang kinukuha ang table.
        confirmation = self._transport.get(plan.definition.current_url)

        if confirmation.body != plan.current_response.body:
            raise InvalidEconomicProviderResponseError(
                "Current NFP release changed during table retrieval"
            )

        return parse_bls_release(
            plan.current_response,
            plan.definition.event_type,
            table_response=table_response,
        )

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kinukuha ang validated releases sa bounded UTC window."""

        if request.capability not in self.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                "BLS observation adapter requires an observations request"
            )

        if request.requested_end - request.requested_start > MAX_OBSERVATION_WINDOW:
            raise UnsupportedEconomicProviderRequestError(
                "BLS observation request exceeds 366 days"
            )

        start_date, end_date = _local_date_bounds(request)

        plans = [
            self._discover_sources(definition) for definition in RELEASE_DEFINITIONS
        ]

        archive_download_count = sum(
            1
            for plan in plans
            for entry in plan.archive.entries
            if start_date <= entry.release_date <= end_date
        )

        # Nagse-set ng upper bound bago mag-download ng releases.
        if archive_download_count > MAX_ARCHIVE_DOWNLOADS:
            raise UnsupportedEconomicProviderRequestError(
                "BLS archive download limit exceeded"
            )

        events: list[ProviderEventRecord] = []
        observations: list[ProviderObservationRecord] = []

        warnings: list[str] = []

        rejected_count = 0

        seen_event_keys: set[str] = set()

        for plan in plans:
            warnings.extend(_coverage_warnings(plan, request))

            parsed_releases: list[ParsedBlsRelease] = []

            current_date = plan.current_metadata.published_at.astimezone(
                BLS_TIMEZONE
            ).date()

            current_is_archived = False

            for entry in plan.archive.entries:
                if not (start_date <= entry.release_date <= end_date):
                    continue

                response = self._transport.get(entry.url)

                parsed = parse_bls_release(
                    response,
                    plan.definition.event_type,
                )

                publication_time = _release_publication_time(parsed)

                published_local_date = publication_time.astimezone(BLS_TIMEZONE).date()

                if published_local_date != entry.release_date:
                    raise InvalidEconomicProviderResponseError(
                        "BLS archive filename date does not "
                        "match release publication date"
                    )

                if entry.release_date == current_date:
                    if (
                        publication_time != plan.current_metadata.published_at
                        or parsed.event.data.reference_period
                        != plan.current_metadata.reference_period
                        or parsed.event.data.provenance.external_id
                        != plan.current_metadata.release_id
                    ):
                        raise InvalidEconomicProviderResponseError(
                            "Current and archived release metadata conflict"
                        )

                    current_is_archived = True

                if _within_window(
                    publication_time,
                    request,
                ):
                    parsed_releases.append(parsed)

            # Current release lamang kung wala pang archive copy.
            if not current_is_archived and _within_window(
                plan.current_metadata.published_at,
                request,
            ):
                parsed_releases.append(self._parse_current_release(plan))

            for parsed in parsed_releases:
                event_key = parsed.event.data.event_key

                if event_key in seen_event_keys:
                    raise InvalidEconomicProviderResponseError(
                        "Multiple conflicting release documents "
                        "for the same economic event"
                    )

                seen_event_keys.add(event_key)

                events.append(parsed.event)

                observations.extend(parsed.observations)

                warnings.extend(parsed.warnings)

                rejected_count += parsed.rejected_count

        events.sort(
            key=lambda record: (
                record.data.provenance.published_at.value,
                record.data.event_key,
            )
        )

        observations.sort(
            key=lambda record: (
                record.data.event_key,
                record.data.indicator.value,
                record.data.value_type.value,
                record.data.reference_period,
            )
        )

        coverage = ProviderCoverage.PARTIAL if warnings else ProviderCoverage.COMPLETE

        return EconomicProviderBatch(
            provider_code=self.code,
            request=request,
            coverage=coverage,
            events=tuple(events),
            observations=tuple(observations),
            rejected_count=rejected_count,
            warnings=tuple(warnings),
        )
