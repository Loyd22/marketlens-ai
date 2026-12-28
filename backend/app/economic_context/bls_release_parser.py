"""Normalization ng official BLS economic release documents."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from app.economic_context.bls_calendar import (
    BLS_PROVIDER_CODE,
    BLS_PUBLISHER,
    BLS_TIMEZONE,
    _CalendarTableParser,
    _parse_reference_period,
    _parse_scheduled_at,
)
from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEvent,
    EconomicEventStatus,
    EconomicEventType,
    EconomicIndicator,
    EconomicObservation,
    EconomicProvenance,
    EconomicTimestamp,
    EconomicValueType,
    TimestampPrecision,
)
from app.economic_context.event_identity import (
    build_us_monthly_event_key,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)
from app.economic_context.provider_contracts import (
    ProviderEventRecord,
    ProviderObservationRecord,
)

MISSING_VALUES = {
    "",
    "-",
    "--",
    "—",
    "–",
    "n/a",
    "na",
}

RELEASE_HEADINGS = {
    EconomicEventType.CPI_RELEASE: ("CONSUMER PRICE INDEX"),
    EconomicEventType.NFP_RELEASE: ("THE EMPLOYMENT SITUATION"),
}

RELEASE_TITLES = {
    EconomicEventType.CPI_RELEASE: ("US Consumer Price Index (CPI)"),
    EconomicEventType.NFP_RELEASE: ("US Nonfarm Payrolls (NFP)"),
}


@dataclass(frozen=True, slots=True)
class BlsReleaseMetadata:
    """Naglalaman ng publication details ng official release."""

    reference_period: date
    published_at: datetime
    release_id: str


@dataclass(frozen=True, slots=True)
class ParsedBlsRelease:
    """Naglalaman ng normalized event at economic observations."""

    event: ProviderEventRecord
    observations: tuple[ProviderObservationRecord, ...]
    rejected_count: int
    warnings: tuple[str, ...]


class _ReleaseDocumentParser(_CalendarTableParser):
    """Kinukuha ang document text at statistical tables."""

    def __init__(self) -> None:
        """Naghahanda ng document text storage."""

        super().__init__()

        self._text_parts: list[str] = []

    def handle_data(self, data: str) -> None:
        """Kinokolekta ang document text at table cell data."""

        super().handle_data(data)

        if data.strip():
            self._text_parts.append(data)

    @property
    def document_text(self) -> str:
        """Ibinabalik ang normalized text ng release document."""

        return " ".join(" ".join(self._text_parts).split())


def _parse_document(
    body: bytes,
) -> _ReleaseDocumentParser:
    """Dine-decode at pina-parse ang official release document."""

    try:
        html = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidEconomicProviderResponseError(
            "BLS release is not valid UTF-8"
        ) from exc

    parser = _ReleaseDocumentParser()

    parser.feed(html)
    parser.close()

    return parser


def _parse_release_metadata(
    document_text: str,
    event_type: EconomicEventType,
    retrieved_at: datetime,
) -> BlsReleaseMetadata:
    """Kinukuha ang reference month at official release timestamp."""

    heading = RELEASE_HEADINGS.get(event_type)

    if heading is None:
        raise InvalidEconomicProviderResponseError("Unsupported BLS release type")

    heading_pattern = (
        rf"\b{re.escape(heading)}"
        r"\s*[-–—]\s*"
        r"([A-Za-z]+\s+\d{4})\b"
    )

    heading_matches = list(
        re.finditer(
            heading_pattern,
            document_text,
            re.IGNORECASE,
        )
    )

    if not heading_matches:
        raise InvalidEconomicProviderResponseError(
            "BLS release reference period was not found"
        )

    try:
        reference_periods = {
            _parse_reference_period(match.group(1)) for match in heading_matches
        }
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid BLS release reference period"
        ) from exc

    if len(reference_periods) != 1:
        raise InvalidEconomicProviderResponseError(
            "Conflicting BLS release reference periods"
        )

    reference_period = reference_periods.pop()

    header_text = document_text[: heading_matches[0].start()]

    release_ids = set(
        re.findall(
            r"\bUSDL-\d{2}-\d{4}\b",
            header_text,
            flags=re.IGNORECASE,
        )
    )

    if len(release_ids) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one BLS release identifier"
        )

    release_id = release_ids.pop().upper()

    timestamp_pattern = (
        r"\bembargoed\s+until\s+"
        r"(?:USDL-\d{2}-\d{4}\s+)?"
        r"(\d{1,2}:\d{2})\s*"
        r"([ap])\.?m\.?\s*"
        r"\(ET\)\s+"
        r"(?:Monday|Tuesday|Wednesday|Thursday|"
        r"Friday|Saturday|Sunday),?\s+"
        r"([A-Za-z]+\.?\s+\d{1,2},\s+\d{4})"
    )

    timestamp_matches = list(
        re.finditer(
            timestamp_pattern,
            header_text,
            re.IGNORECASE,
        )
    )

    if len(timestamp_matches) != 1:
        raise InvalidEconomicProviderResponseError(
            "Official BLS release timestamp was not found"
        )

    match = timestamp_matches[0]

    release_time = f"{match.group(1)} {match.group(2).upper()}M"

    try:
        published_at = _parse_scheduled_at(
            match.group(3),
            release_time,
        )
    except (ValueError, OverflowError) as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid BLS release timestamp"
        ) from exc

    if published_at > retrieved_at:
        raise InvalidEconomicProviderResponseError(
            "BLS release timestamp is after retrieval time"
        )

    local_release_date = published_at.astimezone(BLS_TIMEZONE).date()

    if (
        local_release_date.year,
        local_release_date.month,
    ) <= (
        reference_period.year,
        reference_period.month,
    ):
        raise InvalidEconomicProviderResponseError(
            "BLS release date must follow the reference month"
        )

    return BlsReleaseMetadata(
        reference_period=reference_period,
        published_at=published_at,
        release_id=release_id,
    )


def _parse_numeric_value(
    value: str,
) -> Decimal | None:
    """Kino-convert ang reported value sa Decimal nang walang hula."""

    normalized = value.strip().replace("−", "-")

    if normalized.casefold() in MISSING_VALUES:
        return None

    if not re.fullmatch(
        r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)"
        r"(?:\.\d+)?",
        normalized,
    ):
        raise InvalidEconomicProviderResponseError("Invalid BLS numerical value")

    if len(re.sub(r"[^0-9]", "", normalized)) > 15:
        raise InvalidEconomicProviderResponseError(
            "BLS numerical value exceeds supported precision"
        )

    return Decimal(normalized.replace(",", ""))


def _subtract_months(
    period: date,
    months: int,
) -> date:
    """Kinukuha ang naunang reference month."""

    month_index = period.year * 12 + period.month - 1 - months

    year, month = divmod(month_index, 12)

    return date(year, month + 1, 1)


def _parse_month_header(
    row: tuple[str, ...],
) -> tuple[date, ...] | None:
    """Kinukuha ang reference periods mula sa table header."""

    periods: list[date] = []

    for cell in row:
        normalized = cell.strip()

        if normalized.casefold() in {"", "category"}:
            continue

        # Tinatanggal lamang ang known preliminary marker.
        normalized = re.sub(
            r"\s*\(\s*p\s*\)$",
            "",
            normalized,
            flags=re.IGNORECASE,
        ).strip()

        try:
            period = _parse_reference_period(normalized)
        except ValueError:
            return None

        periods.append(period)

    if len(periods) < 2:
        return None

    if periods != sorted(set(periods)):
        return None

    return tuple(periods)


def _find_named_row(
    table: list[tuple[str, ...]],
    name: str,
) -> tuple[str, ...]:
    """Hinahanap ang eksaktong statistical row."""

    matches = [row for row in table if row and row[0].casefold() == name.casefold()]

    if len(matches) != 1:
        raise InvalidEconomicProviderResponseError(
            f"Expected exactly one BLS row: {name}"
        )

    return matches[0]


def _find_current_month_header(
    rows: list[tuple[str, ...]],
    reference_period: date,
) -> tuple[date, ...]:
    """Hinahanap ang unique header na nagtatapos sa release month."""

    matching_headers = []

    for row in rows:
        periods = _parse_month_header(row)

        if periods and periods[-1] == reference_period:
            matching_headers.append(periods)

    if len(matching_headers) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one matching BLS month header"
        )

    return matching_headers[0]


def _build_version_key(
    prefix: str,
    payload: dict[str, object],
) -> str:
    """Gumagawa ng deterministic SHA-256 version key."""

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    return f"{prefix}:{digest}"


def _provenance_payload(
    provenance: EconomicProvenance,
) -> dict[str, object]:
    """Kinukuha ang stable provenance fields para sa fingerprint."""

    published = provenance.published_at.value

    return {
        "provider_code": provenance.provider_code,
        "publisher": provenance.publisher,
        "external_id": provenance.external_id,
        "source_url": provenance.source_url,
        "source_version": provenance.source_version,
        "published_at": (published.isoformat() if published is not None else None),
        "published_precision": (provenance.published_at.precision.value),
    }


def _build_released_event(
    event_type: EconomicEventType,
    metadata: BlsReleaseMetadata,
    response: EconomicHttpResponse,
) -> ProviderEventRecord:
    """Gumagawa ng released event mula sa publication evidence."""

    publication_timestamp = EconomicTimestamp(
        value=metadata.published_at,
        precision=TimestampPrecision.MINUTE,
    )

    provenance = EconomicProvenance(
        provider_code=BLS_PROVIDER_CODE,
        publisher=BLS_PUBLISHER,
        retrieved_at=response.retrieved_at,
        source_url=response.source_url,
        external_id=metadata.release_id,
        published_at=publication_timestamp,
    )

    event = EconomicEvent(
        event_key=build_us_monthly_event_key(
            event_type,
            metadata.reference_period,
        ),
        event_type=event_type,
        country=EconomicCountry.US,
        title=RELEASE_TITLES[event_type],
        status=EconomicEventStatus.RELEASED,
        reference_period=metadata.reference_period,
        provenance=provenance,
    )

    # Ang publication header ay source evidence,
    # hindi independent measurement ng actual release time.
    payload = {
        "event_key": event.event_key,
        "title": event.title,
        "status": event.status.value,
        "provenance": _provenance_payload(provenance),
    }

    return ProviderEventRecord(
        data=event,
        version_key=_build_version_key(
            "release-v1",
            payload,
        ),
    )


def _build_observation(
    event: EconomicEvent,
    indicator: EconomicIndicator,
    value_type: EconomicValueType,
    value: Decimal,
    reference_period: date,
) -> ProviderObservationRecord:
    """Gumagawa ng sourced at versioned economic observation."""

    observation = EconomicObservation(
        event_key=event.event_key,
        indicator=indicator,
        value_type=value_type,
        value=value,
        reference_period=reference_period,
        provenance=event.provenance,
    )

    payload = {
        "event_key": observation.event_key,
        "indicator": observation.indicator.value,
        "value_type": observation.value_type.value,
        "reference_period": reference_period.isoformat(),
        "value": format(value.normalize(), "f"),
        "provenance": _provenance_payload(observation.provenance),
    }

    return ProviderObservationRecord(
        data=observation,
        version_key=_build_version_key(
            "observation-v1",
            payload,
        ),
    )


class _ObservationCollector:
    """Nagko-collect ng valid observations at missing-data warnings."""

    def __init__(
        self,
        event: EconomicEvent,
    ) -> None:
        """Inihahanda ang observation collection."""

        self.event = event
        self.records: list[ProviderObservationRecord] = []
        self.warnings: list[str] = []
        self.rejected_count = 0

    def add(
        self,
        indicator: EconomicIndicator,
        value_type: EconomicValueType,
        reference_period: date,
        raw_value: str,
        multiplier: Decimal = Decimal("1"),
    ) -> None:
        """Nagdagdag ng valid value o nagre-report ng missing value."""

        try:
            value = _parse_numeric_value(raw_value)
        except InvalidEconomicProviderResponseError:
            value = None

        if value is not None:
            value *= multiplier

            if (
                indicator == EconomicIndicator.NFP_CHANGE
                and value != value.to_integral_value()
            ):
                value = None

        if value is None:
            self.rejected_count += 1

            self.warnings.append(
                f"{indicator.value} "
                f"{value_type.value} "
                f"{reference_period.isoformat()}: "
                "missing or invalid reported value"
            )

            return

        self.records.append(
            _build_observation(
                self.event,
                indicator,
                value_type,
                value,
                reference_period,
            )
        )


def _parse_cpi_observations(
    parser: _ReleaseDocumentParser,
    event: EconomicEvent,
) -> _ObservationCollector:
    """Kinukuha ang CPI at Core CPI observations mula sa Table A."""

    reference_period = event.reference_period

    if reference_period is None:
        raise InvalidEconomicProviderResponseError(
            "CPI event requires a reference period"
        )

    matching_tables: list[list[tuple[str, ...]]] = []

    for table in parser.tables:
        table_text = " ".join(" ".join(row) for row in table).casefold()

        labels = {row[0].casefold() for row in table if row}

        if (
            "seasonally adjusted changes from preceding month" in table_text
            and "all items" in labels
            and "all items less food and energy" in labels
        ):
            matching_tables.append(table)

    if len(matching_tables) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one CPI statistical summary table"
        )

    table = matching_tables[0]

    headline_row = _find_named_row(
        table,
        "All items",
    )

    core_row = _find_named_row(
        table,
        "All items less food and energy",
    )

    header_rows = table[: table.index(headline_row)]

    periods = _find_current_month_header(
        header_rows,
        reference_period,
    )

    header_text = " ".join(" ".join(row) for row in header_rows)

    annual_header = re.search(
        r"\bun\s*-\s*adjusted"
        r"\s+12-mos\.\s+ended\s+"
        r"([A-Za-z]+\.?\s+\d{4})",
        header_text,
        flags=re.IGNORECASE,
    )

    if annual_header is None:
        annual_header = re.search(
            r"\bunadjusted\s+12-mos\.\s+ended\s+"
            r"([A-Za-z]+\.?\s+\d{4})",
            header_text,
            flags=re.IGNORECASE,
        )

    try:
        annual_period = (
            _parse_reference_period(annual_header.group(1))
            if annual_header is not None
            else None
        )
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid CPI annual column reference period"
        ) from exc

    if annual_period != reference_period:
        raise InvalidEconomicProviderResponseError(
            "CPI annual column does not match the release month"
        )

    expected_columns = len(periods) + 2

    if len(headline_row) != expected_columns or len(core_row) != expected_columns:
        raise InvalidEconomicProviderResponseError("Unexpected CPI table column count")

    collector = _ObservationCollector(event)

    previous_period = _subtract_months(
        reference_period,
        1,
    )

    for row, monthly_indicator, annual_indicator in (
        (
            headline_row,
            EconomicIndicator.CPI_MOM,
            EconomicIndicator.CPI_YOY,
        ),
        (
            core_row,
            EconomicIndicator.CORE_CPI_MOM,
            EconomicIndicator.CORE_CPI_YOY,
        ),
    ):
        monthly_values = dict(
            zip(
                periods,
                row[1:-1],
                strict=True,
            )
        )

        collector.add(
            monthly_indicator,
            EconomicValueType.ACTUAL,
            reference_period,
            monthly_values[reference_period],
        )

        collector.add(
            annual_indicator,
            EconomicValueType.ACTUAL,
            reference_period,
            row[-1],
        )

        collector.add(
            monthly_indicator,
            EconomicValueType.PREVIOUS,
            previous_period,
            monthly_values.get(
                previous_period,
                "",
            ),
        )

    return collector


def _parse_nfp_observations(
    parser: _ReleaseDocumentParser,
    event: EconomicEvent,
) -> _ObservationCollector:
    """Kinukuha ang NFP actual at previous reported values."""

    reference_period = event.reference_period

    if reference_period is None:
        raise InvalidEconomicProviderResponseError(
            "NFP event requires a reference period"
        )

    matching_tables: list[list[tuple[str, ...]]] = []

    for table in parser.tables:
        labels = {row[0].casefold() for row in table if row}

        if "total nonfarm" not in labels:
            continue

        total_row = _find_named_row(
            table,
            "Total nonfarm",
        )

        header_text = " ".join(
            " ".join(row) for row in table[: table.index(total_row)]
        ).casefold()

        if (
            "employment by selected industry" in header_text
            and "over-the-month change, in thousands" in header_text
        ):
            matching_tables.append(table)

    if len(matching_tables) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one NFP statistical summary table"
        )

    table = matching_tables[0]

    total_row = _find_named_row(
        table,
        "Total nonfarm",
    )

    periods = _find_current_month_header(
        table[: table.index(total_row)],
        reference_period,
    )

    if len(total_row) != len(periods) + 1:
        raise InvalidEconomicProviderResponseError("Unexpected NFP table column count")

    monthly_values = dict(
        zip(
            periods,
            total_row[1:],
            strict=True,
        )
    )

    collector = _ObservationCollector(event)

    # Ang BLS table ay in thousands kaya kino-convert sa jobs.
    multiplier = Decimal("1000")

    collector.add(
        EconomicIndicator.NFP_CHANGE,
        EconomicValueType.ACTUAL,
        reference_period,
        monthly_values[reference_period],
        multiplier,
    )

    for months_back in (1, 2):
        previous_period = _subtract_months(
            reference_period,
            months_back,
        )

        collector.add(
            EconomicIndicator.NFP_CHANGE,
            EconomicValueType.PREVIOUS,
            previous_period,
            monthly_values.get(previous_period, ""),
            multiplier,
        )

    return collector


def read_bls_release_metadata(
    response: EconomicHttpResponse,
    event_type: EconomicEventType,
) -> BlsReleaseMetadata:
    """Binabasa ang publication metadata nang hindi kinukuha ang values."""

    parser = _parse_document(response.body)

    return _parse_release_metadata(
        parser.document_text,
        event_type,
        response.retrieved_at,
    )


def parse_bls_release(
    response: EconomicHttpResponse,
    event_type: EconomicEventType,
    *,
    table_response: EconomicHttpResponse | None = None,
) -> ParsedBlsRelease:
    """Nino-normalize ang release at optional separate statistical table."""

    if event_type not in RELEASE_HEADINGS:
        raise InvalidEconomicProviderResponseError("Unsupported BLS release type")

    parser = _parse_document(response.body)

    metadata = _parse_release_metadata(
        parser.document_text,
        event_type,
        response.retrieved_at,
    )

    event_record = _build_released_event(
        event_type,
        metadata,
        response,
    )

    observation_event = event_record.data

    if table_response is not None:
        # Ang separate table ay para lamang sa current NFP release.
        if (
            event_type != EconomicEventType.NFP_RELEASE
            or response.source_url != "https://www.bls.gov/news.release/empsit.nr0.htm"
            or table_response.source_url
            != "https://www.bls.gov/news.release/empsit.b.htm"
        ):
            raise InvalidEconomicProviderResponseError(
                "Unexpected separate BLS statistical table"
            )

        if table_response.retrieved_at < response.retrieved_at:
            raise InvalidEconomicProviderResponseError(
                "BLS table retrieval precedes release retrieval"
            )

        parser = _parse_document(table_response.body)

        # Pinapanatili ang tunay na source ng numerical values.
        observation_event = replace(
            observation_event,
            provenance=replace(
                observation_event.provenance,
                source_url=table_response.source_url,
                retrieved_at=table_response.retrieved_at,
            ),
        )

    if event_type == EconomicEventType.CPI_RELEASE:
        collector = _parse_cpi_observations(
            parser,
            observation_event,
        )
    else:
        collector = _parse_nfp_observations(
            parser,
            observation_event,
        )

    has_actual = any(
        record.data.value_type == EconomicValueType.ACTUAL
        for record in collector.records
    )

    if not has_actual:
        collector.warnings.append(
            "Release contains no valid supported actual observations"
        )

    return ParsedBlsRelease(
        event=event_record,
        observations=tuple(collector.records),
        rejected_count=collector.rejected_count,
        warnings=tuple(collector.warnings),
    )
