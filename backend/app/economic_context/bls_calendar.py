"""Adapter para sa official BLS economic release calendars."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEvent,
    EconomicEventStatus,
    EconomicEventType,
    EconomicProvenance,
    EconomicTimestamp,
    TimestampPrecision,
)
from app.economic_context.event_identity import (
    build_us_monthly_event_key,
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
)

BLS_PROVIDER_CODE = "bls"

BLS_PUBLISHER = "U.S. Bureau of Labor Statistics"

BLS_CPI_CALENDAR_URL = "https://www.bls.gov/schedule/news_release/cpi.htm"

BLS_NFP_CALENDAR_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"

BLS_TIMEZONE = ZoneInfo("America/New_York")

EXPECTED_HEADERS = (
    "reference month",
    "release date",
    "release time",
)

MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

MONTH_NUMBERS = {name: number for number, name in enumerate(MONTH_NAMES, start=1)}

MONTH_NUMBERS.update(
    {name[:3]: number for number, name in enumerate(MONTH_NAMES, start=1)}
)

MONTH_NUMBERS["sept"] = 9


@dataclass(slots=True)
class _TableState:
    """Pansamantalang storage ng rows at cells habang nagpa-parse."""

    rows: list[tuple[str, ...]] = field(default_factory=list)
    row: list[str] | None = None
    cell: list[str] | None = None


class _CalendarTableParser(HTMLParser):
    """Kinukuha ang rows at cells mula sa HTML tables."""

    def __init__(self) -> None:
        """Naghahanda ng parser para sa BLS calendar."""

        super().__init__(convert_charrefs=True)

        self.tables: list[list[tuple[str, ...]]] = []
        self._stack: list[_TableState] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        """Sinisimulan ang bagong table, row, o cell."""

        if tag == "table":
            self._stack.append(_TableState())
            return

        if not self._stack:
            return

        state = self._stack[-1]

        if tag == "tr":
            self._finish_row(state)
            state.row = []

        elif tag in {"td", "th"} and state.row is not None:
            self._finish_cell(state)
            state.cell = []

        elif tag == "br" and state.cell is not None:
            state.cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        """Tinatapos ang kasalukuyang cell, row, o table."""

        if not self._stack:
            return

        state = self._stack[-1]

        if tag in {"td", "th"}:
            self._finish_cell(state)

        elif tag == "tr":
            self._finish_row(state)

        elif tag == "table":
            self._finish_row(state)
            self.tables.append(state.rows)
            self._stack.pop()

    def handle_data(self, data: str) -> None:
        """Kinokolekta ang text sa loob ng kasalukuyang cell."""

        if not self._stack:
            return

        state = self._stack[-1]

        if state.cell is not None:
            state.cell.append(data)

    @staticmethod
    def _finish_cell(state: _TableState) -> None:
        """Nililinis at inilalagay ang cell sa kasalukuyang row."""

        if state.cell is None or state.row is None:
            return

        value = " ".join("".join(state.cell).split())

        state.row.append(value)
        state.cell = None

    def _finish_row(self, state: _TableState) -> None:
        """Tinatapos at sine-save ang kasalukuyang row."""

        self._finish_cell(state)

        if state.row is not None:
            if state.row:
                state.rows.append(tuple(state.row))

            state.row = None


@dataclass(frozen=True, slots=True)
class _CalendarDefinition:
    """Naglalaman ng source at event information ng calendar."""

    url: str
    event_type: EconomicEventType
    title: str


@dataclass(frozen=True, slots=True)
class _ParsedCalendar:
    """Naglalaman ng normalized records at parsing warnings."""

    records: tuple[ProviderEventRecord, ...]
    rejected_count: int
    warnings: tuple[str, ...]


CALENDAR_DEFINITIONS = (
    _CalendarDefinition(
        url=BLS_CPI_CALENDAR_URL,
        event_type=EconomicEventType.CPI_RELEASE,
        title="US Consumer Price Index (CPI)",
    ),
    _CalendarDefinition(
        url=BLS_NFP_CALENDAR_URL,
        event_type=EconomicEventType.NFP_RELEASE,
        title="US Nonfarm Payrolls (NFP)",
    ),
)


def _get_month_number(value: str) -> int:
    """Kino-convert ang English month name sa month number."""

    normalized = value.strip().lower().rstrip(".")

    if normalized not in MONTH_NUMBERS:
        raise ValueError("Invalid month name")

    return MONTH_NUMBERS[normalized]


def _parse_reference_period(value: str) -> date:
    """Kino-convert ang reference month sa month-start date."""

    match = re.fullmatch(
        r"([A-Za-z]+\.?)\s+(\d{4})",
        value.strip(),
    )

    if match is None:
        raise ValueError("Invalid reference month")

    month = _get_month_number(match.group(1))
    year = int(match.group(2))

    return date(year, month, 1)


def _parse_release_date(value: str) -> date:
    """Kino-convert ang release date mula sa BLS format."""

    match = re.fullmatch(
        r"([A-Za-z]+\.?)\s+(\d{1,2}),\s+(\d{4})",
        value.strip(),
    )

    if match is None:
        raise ValueError("Invalid release date")

    month = _get_month_number(match.group(1))
    day = int(match.group(2))
    year = int(match.group(3))

    return date(year, month, day)


def _parse_scheduled_at(
    release_date: str,
    release_time: str,
) -> datetime:
    """Kino-convert ang BLS Eastern Time schedule sa UTC."""

    parsed_date = _parse_release_date(release_date)

    match = re.fullmatch(
        r"(\d{1,2}):(\d{2})\s+(AM|PM)",
        release_time.strip(),
        flags=re.IGNORECASE,
    )

    if match is None:
        raise ValueError("Invalid or missing release time")

    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = match.group(3).upper()

    if not 1 <= hour <= 12 or not 0 <= minute <= 59:
        raise ValueError("Invalid release time")

    hour = hour % 12

    if meridiem == "PM":
        hour += 12

    local_time = datetime(
        year=parsed_date.year,
        month=parsed_date.month,
        day=parsed_date.day,
        hour=hour,
        minute=minute,
        tzinfo=BLS_TIMEZONE,
    )

    # Hindi hinuhulaan ang ambiguous o nonexistent DST times.
    if local_time.utcoffset() != local_time.replace(fold=1).utcoffset():
        raise ValueError("Ambiguous or nonexistent local time")

    return local_time.astimezone(timezone.utc)


def _extract_calendar_rows(
    body: bytes,
) -> list[tuple[str, ...]]:
    """Hinahanap ang calendar table gamit ang expected headers."""

    try:
        html = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidEconomicProviderResponseError(
            "BLS calendar is not valid UTF-8"
        ) from exc

    parser = _CalendarTableParser()
    parser.feed(html)
    parser.close()

    matching_tables = []

    for table in parser.tables:
        for index, row in enumerate(table):
            normalized = tuple(cell.casefold() for cell in row)

            if normalized == EXPECTED_HEADERS:
                matching_tables.append(table[index + 1 :])

    if len(matching_tables) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one BLS calendar table"
        )

    if not matching_tables[0]:
        raise InvalidEconomicProviderResponseError(
            "BLS calendar contains no schedule rows"
        )

    return matching_tables[0]


def _build_schedule_version_key(
    event: EconomicEvent,
) -> str:
    """Gumagawa ng stable fingerprint para sa event schedule."""

    scheduled_value = event.scheduled_at.value

    payload = {
        "event_key": event.event_key,
        "title": event.title,
        "status": event.status.value,
        "scheduled_at": (
            scheduled_value.isoformat() if scheduled_value is not None else None
        ),
        "precision": event.scheduled_at.precision.value,
        "provider_code": event.provenance.provider_code,
        "publisher": event.provenance.publisher,
        "source_url": event.provenance.source_url,
    }

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    return f"schedule-v1:{digest}"


def _normalize_calendar_row(
    row: tuple[str, ...],
    definition: _CalendarDefinition,
    response: EconomicHttpResponse,
) -> ProviderEventRecord:
    """Nino-normalize ang isang BLS row bilang economic event."""

    if len(row) != 3:
        raise ValueError("Unexpected calendar row structure")

    reference_month, release_date, release_time = row

    reference_period = _parse_reference_period(reference_month)

    scheduled_at = _parse_scheduled_at(
        release_date,
        release_time,
    )

    # Ang monthly statistics ay hindi pa released
    # bago matapos ang reference month.
    local_release_date = scheduled_at.astimezone(BLS_TIMEZONE).date()

    if (
        local_release_date.year,
        local_release_date.month,
    ) <= (
        reference_period.year,
        reference_period.month,
    ):
        raise ValueError("Release date must follow the reference month")

    event = EconomicEvent(
        event_key=build_us_monthly_event_key(
            definition.event_type,
            reference_period,
        ),
        event_type=definition.event_type,
        country=EconomicCountry.US,
        title=definition.title,
        status=EconomicEventStatus.SCHEDULED,
        reference_period=reference_period,
        scheduled_at=EconomicTimestamp(
            value=scheduled_at,
            precision=TimestampPrecision.MINUTE,
        ),
        provenance=EconomicProvenance(
            provider_code=BLS_PROVIDER_CODE,
            publisher=BLS_PUBLISHER,
            source_url=response.source_url,
            retrieved_at=response.retrieved_at,
        ),
    )

    return ProviderEventRecord(
        data=event,
        version_key=_build_schedule_version_key(event),
    )


def _parse_calendar(
    definition: _CalendarDefinition,
    response: EconomicHttpResponse,
) -> _ParsedCalendar:
    """Nagva-validate at nag-aalis ng duplicate o conflicting rows."""

    rows = _extract_calendar_rows(response.body)

    records: dict[str, ProviderEventRecord] = {}
    conflicting_keys: set[str] = set()

    rejected_count = 0
    warnings: list[str] = []

    for row in rows:
        try:
            record = _normalize_calendar_row(
                row,
                definition,
                response,
            )
        except (ValueError, OverflowError):
            rejected_count += 1
            continue

        event_key = record.data.event_key

        if event_key in conflicting_keys:
            rejected_count += 1
            continue

        existing = records.get(event_key)

        if existing is None:
            records[event_key] = record
            continue

        if existing.version_key == record.version_key:
            # Parehong event at schedule, kaya hindi inuulit.
            continue

        # Hindi pumipili ng schedule kapag conflicting ang source.
        del records[event_key]
        conflicting_keys.add(event_key)
        rejected_count += 2

    if not records:
        raise InvalidEconomicProviderResponseError(
            f"No valid schedule records for {definition.event_type.value}"
        )

    if rejected_count:
        warnings.append(
            f"{definition.event_type.value}: "
            f"{rejected_count} invalid or conflicting "
            "calendar rows rejected"
        )

    ordered_records = tuple(
        sorted(
            records.values(),
            key=lambda record: record.data.event_key,
        )
    )

    return _ParsedCalendar(
        records=ordered_records,
        rejected_count=rejected_count,
        warnings=tuple(warnings),
    )


def _has_monthly_gaps(
    records: tuple[ProviderEventRecord, ...],
) -> bool:
    """Sinusuri kung may nawawalang reference month."""

    month_indexes = sorted(
        period.year * 12 + period.month
        for record in records
        if (period := record.data.reference_period) is not None
    )

    return any(
        current - previous != 1
        for previous, current in zip(
            month_indexes,
            month_indexes[1:],
        )
    )


class BlsCalendarAdapter:
    """External adapter para sa BLS CPI at NFP calendars."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Tumatanggap ng shared HTTP transport."""

        self._transport = transport

    @property
    def code(self) -> str:
        """Ibinabalik ang permanenteng provider code."""

        return BLS_PROVIDER_CODE

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibinabalik ang kasalukuyang supported capability."""

        return frozenset({EconomicProviderCapability.CALENDAR})

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kinukuha ang CPI at NFP schedules sa requested window."""

        if request.capability not in self.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                "BLS calendar adapter supports calendar requests only"
            )

        events: list[ProviderEventRecord] = []
        warnings: list[str] = []

        rejected_count = 0

        for definition in CALENDAR_DEFINITIONS:
            response = self._transport.get(definition.url)

            parsed = _parse_calendar(
                definition,
                response,
            )

            rejected_count += parsed.rejected_count
            warnings.extend(parsed.warnings)

            timestamps = [
                record.data.scheduled_at.value
                for record in parsed.records
                if isinstance(
                    record.data.scheduled_at.value,
                    datetime,
                )
            ]

            earliest = min(timestamps)
            latest = max(timestamps)

            # Hindi ina-assume na complete ang data
            # sa labas ng visible calendar coverage.
            if request.requested_start < earliest or request.requested_end > latest:
                warnings.append(
                    f"{definition.event_type.value}: "
                    "requested window exceeds visible "
                    "calendar boundaries"
                )

            if _has_monthly_gaps(parsed.records):
                warnings.append(
                    f"{definition.event_type.value}: "
                    "calendar contains missing reference months"
                )

            for record in parsed.records:
                scheduled_at = record.data.scheduled_at.value

                if not isinstance(scheduled_at, datetime):
                    continue

                if request.requested_start <= scheduled_at < request.requested_end:
                    events.append(record)

        events.sort(
            key=lambda record: (
                record.data.scheduled_at.value,
                record.data.event_key,
            )
        )

        coverage = ProviderCoverage.PARTIAL if warnings else ProviderCoverage.COMPLETE

        return EconomicProviderBatch(
            provider_code=self.code,
            request=request,
            coverage=coverage,
            events=tuple(events),
            rejected_count=rejected_count,
            warnings=tuple(warnings),
        )
