"""Calendar adapter para sa official Federal Reserve FOMC meetings."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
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
    build_us_fomc_event_key,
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

FED_PROVIDER_CODE = "federal_reserve"

FED_PUBLISHER = "Board of Governors of the Federal Reserve System"

FED_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

FED_TIMEZONE = ZoneInfo("America/New_York")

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

MONTH_NUMBERS = {
    name: number
    for number, name in enumerate(
        MONTH_NAMES,
        start=1,
    )
}

MONTH_NUMBERS.update(
    {
        name[:3]: number
        for number, name in enumerate(
            MONTH_NAMES,
            start=1,
        )
    }
)

MONTH_NUMBERS["sept"] = 9

EVENT_TITLES = {
    EconomicEventType.FED_RATE_DECISION: ("Federal Reserve Interest Rate Decision"),
    EconomicEventType.FOMC_STATEMENT: ("FOMC Monetary Policy Statement"),
}

VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


@dataclass(frozen=True, slots=True)
class FomcCalendarMeeting:
    """Normalized meeting dates at optional official statement URL."""

    start_date: date
    end_date: date
    statement_url: str | None = None


@dataclass(frozen=True, slots=True)
class FomcCalendarSnapshot:
    """Naglalaman ng valid meetings at calendar parsing warnings."""

    meetings: tuple[FomcCalendarMeeting, ...]
    rejected_count: int
    warnings: tuple[str, ...]


@dataclass(slots=True)
class _RawMeeting:
    """Pansamantalang storage ng isang HTML meeting row."""

    year: int | None

    months: list[str] = field(default_factory=list)

    dates: list[str] = field(default_factory=list)

    text_parts: list[str] = field(default_factory=list)

    links: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _HtmlFrame:
    """Nagta-track ng kasalukuyang HTML element."""

    tag: str
    role: str | None = None

    text_parts: list[str] = field(default_factory=list)


class _FomcCalendarParser(HTMLParser):
    """Kinukuha ang year headings at official meeting rows."""

    def __init__(self) -> None:
        """Naghahanda ng HTML parser state."""

        super().__init__(convert_charrefs=True)

        self.meetings: list[_RawMeeting] = []

        self._stack: list[_HtmlFrame] = []

        self._current_year: int | None = None

        self._current_meeting: _RawMeeting | None = None

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        """Kinikilala ang calendar headings, rows, at fields."""

        attributes = dict(attrs)

        classes = set((attributes.get("class") or "").split())

        role: str | None = None

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            role = "heading"

        elif "fomc-meeting" in classes:
            if self._current_meeting is not None:
                raise InvalidEconomicProviderResponseError(
                    "Unexpected nested FOMC meeting row"
                )

            role = "meeting"

            self._current_meeting = _RawMeeting(year=self._current_year)

        elif "fomc-meeting__month" in classes:
            role = "month"

        elif "fomc-meeting__date" in classes:
            role = "date"

        if tag == "a" and self._current_meeting is not None:
            href = attributes.get("href")

            if href:
                self._current_meeting.links.append(href)

        if tag not in VOID_TAGS:
            self._stack.append(
                _HtmlFrame(
                    tag=tag,
                    role=role,
                )
            )

    def handle_data(self, data: str) -> None:
        """Kinokolekta ang relevant calendar text."""

        if self._current_meeting is not None:
            self._current_meeting.text_parts.append(data)

        for frame in self._stack:
            if frame.role in {
                "heading",
                "month",
                "date",
            }:
                frame.text_parts.append(data)

    def handle_endtag(
        self,
        tag: str,
    ) -> None:
        """Tinatapos ang HTML element at relevant calendar field."""

        for index in range(
            len(self._stack) - 1,
            -1,
            -1,
        ):
            if self._stack[index].tag != tag:
                continue

            frames = self._stack[index:]

            del self._stack[index:]

            for frame in reversed(frames):
                self._finish_frame(frame)

            return

    def _finish_frame(
        self,
        frame: _HtmlFrame,
    ) -> None:
        """Inilalagay ang extracted value sa calendar parser state."""

        value = " ".join(" ".join(frame.text_parts).split())

        if frame.role == "heading":
            match = re.fullmatch(
                r"(\d{4})\s+FOMC\s+Meetings",
                value,
                flags=re.IGNORECASE,
            )

            if match is not None:
                self._current_year = int(match.group(1))

        elif frame.role == "month" and self._current_meeting is not None:
            self._current_meeting.months.append(value)

        elif frame.role == "date" and self._current_meeting is not None:
            self._current_meeting.dates.append(value)

        elif frame.role == "meeting" and self._current_meeting is not None:
            self.meetings.append(self._current_meeting)

            self._current_meeting = None


def _get_month_number(
    value: str,
) -> int:
    """Kino-convert ang English month label sa month number."""

    normalized = value.strip().lower().rstrip(".")

    if normalized not in MONTH_NUMBERS:
        raise ValueError("Unknown FOMC month label")

    return MONTH_NUMBERS[normalized]


def _parse_meeting_dates(
    year: int,
    month_label: str,
    date_label: str,
) -> tuple[date, date]:
    """Kino-convert ang single-day, multi-day, at cross-month dates."""

    month_parts = [part.strip() for part in month_label.split("/")]

    if len(month_parts) not in {1, 2}:
        raise ValueError("Unexpected FOMC month label")

    start_month = _get_month_number(month_parts[0])

    end_month = _get_month_number(month_parts[-1])

    if len(month_parts) == 2:
        # Hindi hinuhulaan ang cross-year meeting identity.
        if end_month != start_month + 1:
            raise ValueError("Unsupported cross-year or nonconsecutive months")

    normalized_date = date_label.replace("–", "-").replace("—", "-").strip()

    match = re.fullmatch(
        r"(\d{1,2})"
        r"(?:\s*-\s*(\d{1,2}))?"
        r"\s*\*?",
        normalized_date,
    )

    if match is None:
        raise ValueError("Unexpected FOMC meeting date format")

    start_day = int(match.group(1))

    if match.group(2) is None:
        if len(month_parts) == 2:
            raise ValueError("Cross-month meeting requires two dates")

        end_day = start_day
    else:
        end_day = int(match.group(2))

    start_date = date(
        year,
        start_month,
        start_day,
    )

    end_date = date(
        year,
        end_month,
        end_day,
    )

    duration = (end_date - start_date).days

    if not 0 <= duration <= 7:
        raise ValueError("Unexpected FOMC meeting duration")

    return start_date, end_date


def _find_statement_url(
    links: list[str],
    meeting_date: date,
) -> str | None:
    """Hinahanap ang authorized policy statement link ng meeting."""

    candidates: set[str] = set()

    for href in links:
        try:
            resolved = urljoin(
                FED_CALENDAR_URL,
                href,
            )

            parsed = urlsplit(resolved)
        except ValueError:
            continue

        if (
            parsed.scheme != "https"
            or parsed.netloc != "www.federalreserve.gov"
            or parsed.query
            or parsed.fragment
        ):
            continue

        match = re.fullmatch(
            r"/newsevents/pressreleases/"
            r"monetary(\d{8})a\.htm",
            parsed.path,
        )

        if match is None:
            continue

        try:
            statement_date = datetime.strptime(
                match.group(1),
                "%Y%m%d",
            ).date()
        except ValueError as exc:
            raise ValueError("Invalid statement URL date") from exc

        if statement_date != meeting_date:
            raise ValueError("Statement link date does not match meeting date")

        candidates.add(f"https://www.federalreserve.gov{parsed.path}")

    if len(candidates) > 1:
        raise ValueError("Conflicting statement URLs")

    return next(iter(candidates), None)


def parse_fomc_calendar(
    response: EconomicHttpResponse,
) -> FomcCalendarSnapshot:
    """Nino-normalize ang official FOMC calendar snapshot."""

    try:
        html = response.body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidEconomicProviderResponseError(
            "FOMC calendar is not valid UTF-8"
        ) from exc

    parser = _FomcCalendarParser()

    parser.feed(html)
    parser.close()

    if not parser.meetings:
        raise InvalidEconomicProviderResponseError(
            "No recognized FOMC meeting rows found"
        )

    meetings: dict[
        date,
        FomcCalendarMeeting,
    ] = {}

    conflicting_dates: set[date] = set()

    rejected_count = 0

    for raw in parser.meetings:
        row_text = " ".join(" ".join(raw.text_parts).split()).casefold()

        # Hindi kasama ang strategy-only meetings
        # at notation votes sa regular decision calendar.
        if (
            "notation vote" in row_text
            or "monetary policy strategy meeting" in row_text
        ):
            continue

        try:
            if raw.year is None or len(raw.months) != 1 or len(raw.dates) != 1:
                raise ValueError("Incomplete FOMC meeting row")

            start_date, end_date = _parse_meeting_dates(
                raw.year,
                raw.months[0],
                raw.dates[0],
            )

            statement_url = _find_statement_url(
                raw.links,
                end_date,
            )

            meeting = FomcCalendarMeeting(
                start_date=start_date,
                end_date=end_date,
                statement_url=statement_url,
            )

        except (ValueError, OverflowError):
            rejected_count += 1
            continue

        if end_date in conflicting_dates:
            rejected_count += 1
            continue

        existing = meetings.get(end_date)

        if existing is None:
            meetings[end_date] = meeting
            continue

        if existing == meeting:
            continue

        # Hindi pumipili sa conflicting source records.
        del meetings[end_date]

        conflicting_dates.add(end_date)

        rejected_count += 2

    if not meetings:
        raise InvalidEconomicProviderResponseError(
            "No valid FOMC monetary policy meetings found"
        )

    warnings: list[str] = []

    if rejected_count:
        warnings.append(
            f"FOMC calendar rejected {rejected_count} invalid or conflicting rows"
        )

    return FomcCalendarSnapshot(
        meetings=tuple(
            sorted(
                meetings.values(),
                key=lambda meeting: meeting.end_date,
            )
        ),
        rejected_count=rejected_count,
        warnings=tuple(warnings),
    )


def _local_day_bounds(
    meeting_date: date,
) -> tuple[datetime, datetime]:
    """Kinukuha ang UTC boundaries ng Eastern Time calendar day."""

    start = datetime.combine(
        meeting_date,
        time.min,
        tzinfo=FED_TIMEZONE,
    )

    end = datetime.combine(
        meeting_date + timedelta(days=1),
        time.min,
        tzinfo=FED_TIMEZONE,
    )

    return (
        start.astimezone(timezone.utc),
        end.astimezone(timezone.utc),
    )


def _build_event_record(
    meeting: FomcCalendarMeeting,
    event_type: EconomicEventType,
    response: EconomicHttpResponse,
) -> ProviderEventRecord:
    """Gumagawa ng date-only scheduled economic event."""

    event = EconomicEvent(
        event_key=build_us_fomc_event_key(
            event_type,
            meeting.end_date,
        ),
        event_type=event_type,
        country=EconomicCountry.US,
        title=EVENT_TITLES[event_type],
        status=EconomicEventStatus.SCHEDULED,
        scheduled_at=EconomicTimestamp(
            value=meeting.end_date,
            precision=TimestampPrecision.DATE_ONLY,
        ),
        provenance=EconomicProvenance(
            provider_code=FED_PROVIDER_CODE,
            publisher=FED_PUBLISHER,
            source_url=response.source_url,
            retrieved_at=response.retrieved_at,
        ),
    )

    # Hindi kasama ang retrieval time sa version fingerprint.
    payload = {
        "event_key": event.event_key,
        "title": event.title,
        "status": event.status.value,
        "scheduled_date": meeting.end_date.isoformat(),
        "precision": event.scheduled_at.precision.value,
        "provider_code": FED_PROVIDER_CODE,
        "publisher": FED_PUBLISHER,
        "source_url": response.source_url,
    }

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    return ProviderEventRecord(
        data=event,
        version_key=f"fed-schedule-v1:{digest}",
    )


class FederalReserveCalendarAdapter:
    """External calendar adapter para sa Federal Reserve."""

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
        """Tinutukoy ang supported calendar capability."""

        return frozenset({EconomicProviderCapability.CALENDAR})

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kinukuha ang FOMC events sa requested UTC window."""

        if request.capability not in self.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                "Federal Reserve calendar adapter requires a calendar request"
            )

        response = self._transport.get(FED_CALENDAR_URL)

        snapshot = parse_fomc_calendar(response)

        events: list[ProviderEventRecord] = []

        warnings = list(snapshot.warnings)

        earliest_day, _ = _local_day_bounds(snapshot.meetings[0].end_date)

        _, latest_day = _local_day_bounds(snapshot.meetings[-1].end_date)

        if request.requested_start < earliest_day or request.requested_end > latest_day:
            warnings.append("Requested window exceeds visible FOMC calendar boundaries")

        for meeting in snapshot.meetings:
            day_start, day_end = _local_day_bounds(meeting.end_date)

            # Date-only events ay kasama kapag may day overlap.
            overlaps_window = (
                day_start < request.requested_end and day_end > request.requested_start
            )

            if not overlaps_window:
                continue

            # Hindi matitiyak ang exact event inclusion
            # kapag bahagi lamang ng local day ang requested.
            if request.requested_start > day_start or request.requested_end < day_end:
                warnings.append(
                    f"FOMC event on "
                    f"{meeting.end_date.isoformat()} "
                    "has date-only precision and partially "
                    "overlaps the requested window"
                )

            for event_type in (
                EconomicEventType.FED_RATE_DECISION,
                EconomicEventType.FOMC_STATEMENT,
            ):
                events.append(
                    _build_event_record(
                        meeting,
                        event_type,
                        response,
                    )
                )

        coverage = ProviderCoverage.PARTIAL if warnings else ProviderCoverage.COMPLETE

        return EconomicProviderBatch(
            provider_code=self.code,
            request=request,
            coverage=coverage,
            events=tuple(events),
            rejected_count=snapshot.rejected_count,
            warnings=tuple(warnings),
        )
