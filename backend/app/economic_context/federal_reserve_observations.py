"""Observation adapter para sa official Federal Reserve rate decisions."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.economic_context.contracts import (
    EconomicEventType,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.federal_reserve_calendar import (
    FED_CALENDAR_URL,
    FED_PROVIDER_CODE,
    FomcCalendarMeeting,
    _local_day_bounds,
    parse_fomc_calendar,
)
from app.economic_context.federal_reserve_statement import (
    ParsedFomcStatement,
    parse_fomc_statement,
)
from app.economic_context.http_transport import (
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

MAX_OBSERVATION_WINDOW = timedelta(days=366)

MAX_STATEMENT_DOWNLOADS = 16


def _meeting_overlaps_window(
    meeting: FomcCalendarMeeting,
    request: EconomicProviderRequest,
) -> bool:
    """Sinusuri kung maaaring kasama ang meeting sa requested period."""

    day_start, day_end = _local_day_bounds(meeting.end_date)

    return day_start < request.requested_end and day_end > request.requested_start


def _publication_window_match(
    parsed: ParsedFomcStatement,
    request: EconomicProviderRequest,
) -> tuple[bool, bool]:
    """Sinusuri ang publication window at timestamp uncertainty."""

    statement = next(
        (
            record.data
            for record in parsed.events
            if record.data.event_type == EconomicEventType.FOMC_STATEMENT
        ),
        None,
    )

    if statement is None:
        raise InvalidEconomicProviderResponseError(
            "Parsed release has no FOMC statement event"
        )

    published_at = statement.provenance.published_at

    value = published_at.value

    if isinstance(value, datetime):
        return (
            request.requested_start <= value < request.requested_end,
            False,
        )

    if (
        isinstance(value, date)
        and published_at.precision == TimestampPrecision.DATE_ONLY
    ):
        day_start, day_end = _local_day_bounds(value)

        overlaps = (
            day_start < request.requested_end and day_end > request.requested_start
        )

        partial_overlap = overlaps and (
            request.requested_start > day_start or request.requested_end < day_end
        )

        return overlaps, partial_overlap

    raise InvalidEconomicProviderResponseError(
        "FOMC statement has no supported publication timestamp"
    )


class FederalReserveObservationAdapter:
    """Kinukuha ang official FOMC statements at rate observations."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Tumatanggap ng existing shared HTTP transport."""

        self._transport = transport

    @property
    def code(self) -> str:
        """Ibinabalik ang permanent Federal Reserve provider code."""

        return FED_PROVIDER_CODE

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Tinutukoy ang supported observation capability."""

        return frozenset(
            {
                EconomicProviderCapability.OBSERVATIONS,
            }
        )

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kinukuha ang validated rate decisions sa requested period."""

        if request.capability not in self.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                "Federal Reserve observation adapter requires an observations request"
            )

        if request.requested_end - request.requested_start > MAX_OBSERVATION_WINDOW:
            raise UnsupportedEconomicProviderRequestError(
                "Federal Reserve observation request exceeds 366 days"
            )

        calendar_response = self._transport.get(FED_CALENDAR_URL)

        snapshot = parse_fomc_calendar(calendar_response)

        warnings = list(snapshot.warnings)

        rejected_count = snapshot.rejected_count

        earliest_day, _ = _local_day_bounds(snapshot.meetings[0].end_date)

        _, latest_day = _local_day_bounds(snapshot.meetings[-1].end_date)

        if request.requested_start < earliest_day or request.requested_end > latest_day:
            warnings.append(
                "Requested observation window exceeds visible FOMC calendar boundaries"
            )

        # Hindi pa available ang future economic observations.
        if request.requested_end > calendar_response.retrieved_at:
            warnings.append("Requested observation window includes future time")

        selected_meetings = [
            meeting
            for meeting in snapshot.meetings
            if _meeting_overlaps_window(
                meeting,
                request,
            )
        ]

        statement_count = sum(
            1 for meeting in selected_meetings if meeting.statement_url is not None
        )

        # Nililimitahan ang downloads bago mag-request ng statements.
        if statement_count > MAX_STATEMENT_DOWNLOADS:
            raise UnsupportedEconomicProviderRequestError(
                "Federal Reserve statement download limit exceeded"
            )

        events: list[ProviderEventRecord] = []

        observations: list[ProviderObservationRecord] = []

        seen_event_keys: set[str] = set()

        for meeting in selected_meetings:
            if meeting.statement_url is None:
                warnings.append(
                    f"FOMC meeting on "
                    f"{meeting.end_date.isoformat()} "
                    "has no available official statement link"
                )

                continue

            response = self._transport.get(meeting.statement_url)

            if response.source_url != meeting.statement_url:
                raise InvalidEconomicProviderResponseError(
                    "Retrieved statement URL does not match "
                    "the discovered calendar link"
                )

            parsed = parse_fomc_statement(
                response,
                expected_meeting_date=meeting.end_date,
            )

            included, uncertain = _publication_window_match(
                parsed,
                request,
            )

            if not included:
                continue

            if uncertain:
                warnings.append(
                    f"FOMC statement on "
                    f"{meeting.end_date.isoformat()} "
                    "has date-only publication precision "
                    "and partially overlaps the requested window"
                )

            for event_record in parsed.events:
                event_key = event_record.data.event_key

                if event_key in seen_event_keys:
                    raise InvalidEconomicProviderResponseError(
                        "Duplicate Federal Reserve release event"
                    )

                seen_event_keys.add(event_key)

                events.append(event_record)

            observations.extend(parsed.observations)

            warnings.extend(parsed.warnings)

            rejected_count += parsed.rejected_count

        events.sort(key=lambda record: record.data.event_key)

        observations.sort(
            key=lambda record: (
                record.data.event_key,
                record.data.indicator.value,
                record.data.value_type.value,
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
