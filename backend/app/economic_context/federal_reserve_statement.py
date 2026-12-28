"""Normalization ng official FOMC statements at interest rate decisions."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urlsplit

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
    build_us_fomc_event_key,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
)
from app.economic_context.federal_reserve_calendar import (
    EVENT_TITLES,
    FED_PROVIDER_CODE,
    FED_PUBLISHER,
    FED_TIMEZONE,
    MONTH_NUMBERS,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)
from app.economic_context.provider_contracts import (
    ProviderEventRecord,
    ProviderObservationRecord,
)

FOMC_STATEMENT_TITLE = "Federal Reserve issues FOMC statement"

RATE_TOKEN = (
    r"(?:"
    r"\d{1,3}-\d{1,2}/\d{1,2}"
    r"|\d{1,2}/\d{1,2}"
    r"|\d{1,3}(?:\.\d{1,8})?"
    r")"
)

DECISION_PATTERN = re.compile(
    rf"\bcommittee\s+decided\s+to\s+"
    rf"(?P<action>maintain|raise|lower|increase|reduce)"
    rf"\s+the\s+target\s+range\s+for\s+"
    rf"the\s+federal\s+funds\s+rate\s+"
    rf"(?:"
    rf"at\s+"
    rf"|to\s+"
    rf"|by\s+{RATE_TOKEN}\s+percentage\s+points?\s+to\s+"
    rf")"
    rf"(?P<lower>{RATE_TOKEN})"
    rf"\s+to\s+"
    rf"(?P<upper>{RATE_TOKEN})"
    rf"\s+percent\b",
    flags=re.IGNORECASE,
)

PUBLICATION_TIME_PATTERN = re.compile(
    r"^For release at\s+"
    r"(\d{1,2}):(\d{2})\s*"
    r"([ap])\.?m\.?\s+"
    r"(EST|EDT|ET)\b",
    flags=re.IGNORECASE,
)

UNICODE_FRACTIONS = {
    "¼": "1/4",
    "½": "1/2",
    "¾": "3/4",
}


@dataclass(frozen=True, slots=True)
class FomcStatementMetadata:
    """Naglalaman ng official statement publication metadata."""

    meeting_date: date
    published_at: EconomicTimestamp
    external_id: str


@dataclass(frozen=True, slots=True)
class FederalFundsTargetRange:
    """Naglalaman ng validated lower at upper policy rate bounds."""

    lower: Decimal
    upper: Decimal


@dataclass(frozen=True, slots=True)
class ParsedFomcStatement:
    """Normalized output ng official FOMC statement."""

    events: tuple[ProviderEventRecord, ...]
    observations: tuple[ProviderObservationRecord, ...]
    rejected_count: int
    warnings: tuple[str, ...]


class _StatementHtmlParser(HTMLParser):
    """Kinukuha ang visible document text at iniiwasan ang scripts."""

    def __init__(self) -> None:
        """Naghahanda ng document text collection."""

        super().__init__(convert_charrefs=True)

        self._text_parts: list[str] = []

        self._ignored_tags: list[str] = []

        self._inside_body = False

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        """Tinutukoy ang document body at ignored HTML elements."""

        if tag == "body":
            self._inside_body = True

        if tag in {
            "script",
            "style",
            "noscript",
        }:
            self._ignored_tags.append(tag)

    def handle_endtag(
        self,
        tag: str,
    ) -> None:
        """Tinatapos ang body o kasalukuyang ignored element."""

        if tag == "body":
            self._inside_body = False

        if self._ignored_tags and tag == self._ignored_tags[-1]:
            self._ignored_tags.pop()

    def handle_data(
        self,
        data: str,
    ) -> None:
        """Kinokolekta ang visible text mula sa document body."""

        if self._inside_body and not self._ignored_tags and data.strip():
            self._text_parts.append(data)

    @property
    def text(self) -> str:
        """Ibinabalik ang normalized official document text."""

        return " ".join(" ".join(self._text_parts).split())


def _extract_document_text(
    response: EconomicHttpResponse,
) -> str:
    """Dine-decode ang HTML release at kinukuha ang visible content."""

    try:
        html = response.body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidEconomicProviderResponseError(
            "FOMC statement is not valid UTF-8"
        ) from exc

    parser = _StatementHtmlParser()

    parser.feed(html)
    parser.close()

    if not parser.text:
        raise InvalidEconomicProviderResponseError(
            "FOMC statement contains no readable body"
        )

    return parser.text


def _validate_statement_url(
    url: str,
    expected_meeting_date: date,
) -> str:
    """Vina-validate ang official statement host, path, at date."""

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid FOMC statement URL"
        ) from exc

    if (
        parsed.scheme != "https"
        or parsed.netloc != "www.federalreserve.gov"
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidEconomicProviderResponseError("Unapproved FOMC statement URL")

    match = re.fullmatch(
        r"/newsevents/pressreleases/"
        r"(monetary(\d{8})a)\.htm",
        parsed.path,
    )

    if match is None:
        raise InvalidEconomicProviderResponseError("Unexpected FOMC statement URL path")

    try:
        statement_date = datetime.strptime(
            match.group(2),
            "%Y%m%d",
        ).date()
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid FOMC statement filename date"
        ) from exc

    if statement_date != expected_meeting_date:
        raise InvalidEconomicProviderResponseError(
            "FOMC statement URL date does not match meeting date"
        )

    return match.group(1)


def _parse_statement_date(
    value: str,
) -> date:
    """Kino-convert ang official publication date sa date object."""

    match = re.fullmatch(
        r"([A-Za-z]+\.?)\s+(\d{1,2}),\s+(\d{4})",
        value.strip(),
    )

    if match is None:
        raise InvalidEconomicProviderResponseError("Invalid FOMC statement date")

    month_name = match.group(1).lower().rstrip(".")

    if month_name not in MONTH_NUMBERS:
        raise InvalidEconomicProviderResponseError("Unknown FOMC publication month")

    try:
        return date(
            int(match.group(3)),
            MONTH_NUMBERS[month_name],
            int(match.group(2)),
        )
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid FOMC publication date"
        ) from exc


def _parse_publication_timestamp(
    statement_date: date,
    remaining_text: str,
    retrieved_at: datetime,
) -> EconomicTimestamp:
    """Pinapanatili ang official release time at tunay nitong precision."""

    match = PUBLICATION_TIME_PATTERN.match(remaining_text)

    if match is None:
        # Hindi ginagawang date-only ang malformed explicit release time.
        if remaining_text.casefold().startswith("for release at"):
            raise InvalidEconomicProviderResponseError(
                "Unsupported FOMC publication time format"
            )

        retrieval_date = retrieved_at.astimezone(FED_TIMEZONE).date()

        if statement_date > retrieval_date:
            raise InvalidEconomicProviderResponseError(
                "FOMC publication date is after retrieval date"
            )

        # Walang hinuhulaang timestamp kapag date lamang ang available.
        return EconomicTimestamp(
            value=statement_date,
            precision=TimestampPrecision.DATE_ONLY,
        )

    hour = int(match.group(1))

    minute = int(match.group(2))

    meridiem = match.group(3).lower()

    timezone_label = match.group(4).upper()

    if not 1 <= hour <= 12 or not 0 <= minute <= 59:
        raise InvalidEconomicProviderResponseError("Invalid FOMC publication time")

    hour = hour % 12

    if meridiem == "p":
        hour += 12

    local_time = datetime(
        year=statement_date.year,
        month=statement_date.month,
        day=statement_date.day,
        hour=hour,
        minute=minute,
        tzinfo=FED_TIMEZONE,
    )

    # Hindi hinuhulaan ang ambiguous o nonexistent DST time.
    if local_time.utcoffset() != local_time.replace(fold=1).utcoffset():
        raise InvalidEconomicProviderResponseError(
            "Ambiguous or nonexistent FOMC publication time"
        )

    if timezone_label in {"EST", "EDT"} and timezone_label != local_time.tzname():
        raise InvalidEconomicProviderResponseError(
            "FOMC timezone label conflicts with release date"
        )

    published_at = local_time.astimezone(timezone.utc)

    if published_at > retrieved_at:
        raise InvalidEconomicProviderResponseError(
            "FOMC publication timestamp is after retrieval time"
        )

    return EconomicTimestamp(
        value=published_at,
        precision=TimestampPrecision.MINUTE,
    )


def _extract_statement_metadata(
    document_text: str,
    response: EconomicHttpResponse,
    expected_meeting_date: date,
) -> tuple[FomcStatementMetadata, str]:
    """Kinukuha ang official publication metadata at statement body."""

    external_id = _validate_statement_url(
        response.source_url,
        expected_meeting_date,
    )

    pattern = (
        r"\b([A-Za-z]+\.?\s+\d{1,2},\s+\d{4})"
        rf"\s+{re.escape(FOMC_STATEMENT_TITLE)}\b"
    )

    matches = list(
        re.finditer(
            pattern,
            document_text,
            flags=re.IGNORECASE,
        )
    )

    if len(matches) != 1:
        raise InvalidEconomicProviderResponseError(
            "Expected exactly one dated FOMC statement heading"
        )

    match = matches[0]

    statement_date = _parse_statement_date(match.group(1))

    if statement_date != expected_meeting_date:
        raise InvalidEconomicProviderResponseError(
            "FOMC document date does not match meeting date"
        )

    statement_body = document_text[match.end() :].strip()

    published_at = _parse_publication_timestamp(
        statement_date,
        statement_body,
        response.retrieved_at,
    )

    # Inaalis ang footer metadata mula sa statement text.
    footer_match = re.search(
        r"For media inquiries|Last Update:",
        statement_body,
        flags=re.IGNORECASE,
    )

    if footer_match is not None:
        statement_body = statement_body[: footer_match.start()].strip()

    if not statement_body:
        raise InvalidEconomicProviderResponseError("FOMC statement body is empty")

    return (
        FomcStatementMetadata(
            meeting_date=statement_date,
            published_at=published_at,
            external_id=external_id,
        ),
        statement_body,
    )


def _normalize_rate_text(
    value: str,
) -> str:
    """Nino-normalize ang Unicode hyphens at fraction characters."""

    normalized = value

    for char in (
        "‑",
        "–",
        "—",
        "−",
        "‐",
        "\u00ad",
    ):
        normalized = normalized.replace(
            char,
            "-",
        )

    normalized = normalized.replace(
        "⁄",
        "/",
    )

    for symbol, fraction in UNICODE_FRACTIONS.items():
        # Halimbawa: 3½ ay magiging 3-1/2.
        normalized = re.sub(
            rf"(\d)\s*{re.escape(symbol)}",
            rf"\1-{fraction}",
            normalized,
        )

        normalized = normalized.replace(
            symbol,
            fraction,
        )

    normalized = re.sub(
        r"\s*/\s*",
        "/",
        normalized,
    )

    normalized = re.sub(
        r"(?<=\d)\s*-\s*(?=\d)",
        "-",
        normalized,
    )

    normalized = re.sub(
        r"(\d+)\s+(\d+/\d+)",
        r"\1-\2",
        normalized,
    )

    return normalized


def _parse_rate_value(
    raw_value: str,
) -> Decimal:
    """Kino-convert ang decimal o fraction rate nang walang rounding."""

    value = _normalize_rate_text(raw_value.strip())

    if re.fullmatch(
        r"\d{1,3}(?:\.\d{1,8})?",
        value,
    ):
        return Decimal(value)

    match = re.fullmatch(
        r"(?:(\d{1,3})-)?"
        r"(\d{1,2})/(\d{1,2})",
        value,
    )

    if match is None:
        raise ValueError("Unsupported Federal Reserve rate format")

    whole = int(match.group(1) or "0")

    numerator = int(match.group(2))

    denominator = int(match.group(3))

    if denominator not in {2, 4, 8} or not 0 < numerator < denominator:
        raise ValueError("Unsupported or invalid Federal Reserve fraction")

    # Exact ang supported fractions sa Decimal representation.
    return Decimal(whole) + Decimal(numerator) / Decimal(denominator)


def extract_federal_funds_target_range(
    statement_body: str,
) -> FederalFundsTargetRange:
    """Kinukuha lamang ang official decision ng buong committee."""

    normalized = _normalize_rate_text(statement_body)

    # Hindi ginagamit ang dissenting member rate proposals.
    voting_match = re.search(
        r"\bVoting\s+for\b"
        r"|\bVoting\s+against\b",
        normalized,
        flags=re.IGNORECASE,
    )

    if voting_match is not None:
        normalized = normalized[: voting_match.start()]

    matches = list(DECISION_PATTERN.finditer(normalized))

    if len(matches) != 1:
        raise ValueError("Expected exactly one official federal funds target range")

    match = matches[0]

    lower = _parse_rate_value(match.group("lower"))

    upper = _parse_rate_value(match.group("upper"))

    if not (Decimal("0") <= lower < upper <= Decimal("100")):
        raise ValueError("Invalid federal funds target range")

    return FederalFundsTargetRange(
        lower=lower,
        upper=upper,
    )


def _version_key(
    prefix: str,
    payload: dict[str, object],
) -> str:
    """Gumagawa ng deterministic content-based version fingerprint."""

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    return f"{prefix}:{digest}"


def _provenance_payload(
    provenance: EconomicProvenance,
) -> dict[str, object]:
    """Kinukuha ang stable source fields para sa version identity."""

    published_at = provenance.published_at.value

    return {
        "provider_code": provenance.provider_code,
        "publisher": provenance.publisher,
        "external_id": provenance.external_id,
        "source_url": provenance.source_url,
        "source_version": provenance.source_version,
        "published_at": (
            published_at.isoformat() if published_at is not None else None
        ),
        "published_precision": (provenance.published_at.precision.value),
    }


def _build_released_event(
    event_type: EconomicEventType,
    metadata: FomcStatementMetadata,
    provenance: EconomicProvenance,
    statement_digest: str | None = None,
) -> ProviderEventRecord:
    """Gumagawa ng released event gamit ang official statement evidence."""

    event = EconomicEvent(
        event_key=build_us_fomc_event_key(
            event_type,
            metadata.meeting_date,
        ),
        event_type=event_type,
        country=EconomicCountry.US,
        title=EVENT_TITLES[event_type],
        status=EconomicEventStatus.RELEASED,
        provenance=provenance,
    )

    payload = {
        "event_key": event.event_key,
        "title": event.title,
        "status": event.status.value,
        "provenance": _provenance_payload(provenance),
        "statement_digest": statement_digest,
    }

    return ProviderEventRecord(
        data=event,
        version_key=_version_key(
            "fed-release-v1",
            payload,
        ),
    )


def _build_rate_observation(
    event: EconomicEvent,
    indicator: EconomicIndicator,
    value: Decimal,
) -> ProviderObservationRecord:
    """Gumagawa ng versioned actual interest rate observation."""

    observation = EconomicObservation(
        event_key=event.event_key,
        indicator=indicator,
        value_type=EconomicValueType.ACTUAL,
        value=value,
        reference_period=None,
        provenance=event.provenance,
    )

    payload = {
        "event_key": observation.event_key,
        "indicator": observation.indicator.value,
        "value_type": observation.value_type.value,
        "value": format(value.normalize(), "f"),
        "reference_period": None,
        "provenance": _provenance_payload(observation.provenance),
    }

    return ProviderObservationRecord(
        data=observation,
        version_key=_version_key(
            "fed-observation-v1",
            payload,
        ),
    )


def parse_fomc_statement(
    response: EconomicHttpResponse,
    expected_meeting_date: date,
) -> ParsedFomcStatement:
    """Nino-normalize ang official statement at interest rate decision."""

    if not isinstance(expected_meeting_date, date) or isinstance(
        expected_meeting_date, datetime
    ):
        raise InvalidEconomicProviderResponseError(
            "Expected FOMC meeting date must be a date"
        )

    document_text = _extract_document_text(response)

    metadata, statement_body = _extract_statement_metadata(
        document_text,
        response,
        expected_meeting_date,
    )

    provenance = EconomicProvenance(
        provider_code=FED_PROVIDER_CODE,
        publisher=FED_PUBLISHER,
        retrieved_at=response.retrieved_at,
        source_url=response.source_url,
        external_id=metadata.external_id,
        published_at=metadata.published_at,
    )

    # Binabantayan din ang pagbabago sa statement text.
    statement_digest = hashlib.sha256(statement_body.encode("utf-8")).hexdigest()

    statement_event = _build_released_event(
        EconomicEventType.FOMC_STATEMENT,
        metadata,
        provenance,
        statement_digest=statement_digest,
    )

    try:
        target_range = extract_federal_funds_target_range(statement_body)
    except ValueError:
        # Valid statement pa rin kahit hindi ma-parse ang rate range.
        # Hindi gumagawa ng fabricated interest rate decision.
        return ParsedFomcStatement(
            events=(statement_event,),
            observations=(),
            rejected_count=2,
            warnings=(
                "Unable to extract a validated official federal funds target range",
            ),
        )

    decision_event = _build_released_event(
        EconomicEventType.FED_RATE_DECISION,
        metadata,
        provenance,
    )

    observations = (
        _build_rate_observation(
            decision_event.data,
            EconomicIndicator.FED_RATE_LOWER,
            target_range.lower,
        ),
        _build_rate_observation(
            decision_event.data,
            EconomicIndicator.FED_RATE_UPPER,
            target_range.upper,
        ),
    )

    return ParsedFomcStatement(
        events=(
            statement_event,
            decision_event,
        ),
        observations=observations,
        rejected_count=0,
        warnings=(),
    )
