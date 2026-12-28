"""Official RSS integration para sa economic news."""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree

from app.economic_context.contracts import (
    EconomicNewsArticle,
    EconomicNewsCategory,
    EconomicProvenance,
    EconomicTimestamp,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
    ProviderNewsRecord,
)

RSS_MEDIA_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/xml",
        "text/xml",
    }
)

RSS_DATE_PATTERN = re.compile(
    r"(?:[A-Za-z]{3},\s*)?"
    r"\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\s+"
    r"\d{1,2}:\d{2}(?P<seconds>:\d{2})?\s+"
    r"(?:[+-]\d{4}|GMT|UTC|UT|EST|EDT|CST|CDT|MST|MDT|PST|PDT)"
)


@dataclass(frozen=True, slots=True)
class RssFeedDefinition:
    """Configuration ng isang authorized RSS feed."""

    url: str
    allowed_host: str
    category: EconomicNewsCategory
    recurring_article_url: bool = False


def parse_rss_timestamp(value: str) -> EconomicTimestamp:
    """I-convert ang official RSS publication time sa UTC."""

    normalized = value.strip()

    match = RSS_DATE_PATTERN.fullmatch(normalized)

    if match is None:
        raise ValueError("Unsupported RSS publication timestamp.")

    parsed = parsedate_to_datetime(normalized)

    if parsed is None or parsed.utcoffset() is None:
        raise ValueError("RSS timestamp requires a known timezone.")

    precision = (
        TimestampPrecision.SECOND
        if match.group("seconds") is not None
        else TimestampPrecision.MINUTE
    )

    return EconomicTimestamp(
        value=parsed.astimezone(UTC),
        precision=precision,
    )


def parse_rss_document(body: bytes) -> list[ElementTree.Element]:
    """Basahin ang RSS XML nang hindi pinapayagan ang unsafe declarations."""

    try:
        document = body.decode("utf-8-sig")

        if "\x00" in document:
            raise ValueError("Invalid XML encoding.")

        if re.search(
            r"<!\s*(DOCTYPE|ENTITY)\b",
            document,
            flags=re.IGNORECASE,
        ):
            raise ValueError("XML declarations are not allowed.")

        root = ElementTree.fromstring(document)

    except (UnicodeError, ValueError, ElementTree.ParseError) as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid or unsafe RSS document."
        ) from exc

    if root.tag != "rss" or root.get("version") != "2.0":
        raise InvalidEconomicProviderResponseError("Unsupported RSS document format.")

    channels = root.findall("channel")

    if len(channels) != 1:
        raise InvalidEconomicProviderResponseError(
            "RSS document must contain exactly one channel."
        )

    return channels[0].findall("item")


def required_item_text(
    item: ElementTree.Element,
    element_name: str,
) -> str:
    """Kunin ang required text mula sa RSS item."""

    elements = item.findall(element_name)

    if len(elements) != 1:
        raise ValueError(f"RSS item requires exactly one {element_name}.")

    value = elements[0].text

    if value is None or not value.strip():
        raise ValueError(f"RSS item has an empty {element_name}.")

    return value.strip()


def validate_article_url(
    value: str,
    allowed_host: str,
) -> str:
    """Tiyaking official at ligtas ang article link."""

    if any(character.isspace() for character in value):
        raise ValueError("Invalid article URL.")

    parsed = urlsplit(value)

    if (
        parsed.scheme not in {"https", "http"}
        or parsed.hostname != allowed_host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or parsed.fragment
        or not parsed.path.startswith("/")
        or "\\" in value
    ):
        raise ValueError("Unauthorized RSS article URL.")

    # HTTPS ang gagamitin para sa official source link.
    return parsed._replace(scheme="https").geturl()


def create_article_key(
    *,
    provider_code: str,
    article_url: str,
    published_at: datetime,
    recurring_article_url: bool,
) -> str:
    """Gumawa ng deterministic identity para sa economic news."""

    identity = f"{provider_code}\n{article_url}"

    # Maaaring gamitin muli ng BLS ang parehong release URL.
    if recurring_article_url:
        identity += f"\n{published_at.isoformat()}"

    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()

    return f"rss:v1:{digest}"


class RssEconomicNewsAdapter:
    """Kumukuha at nagno-normalize ng official economic news."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
        *,
        provider_code: str,
        publisher: str,
        feeds: tuple[RssFeedDefinition, ...],
    ) -> None:
        """Ihanda ang transport at authorized feed configurations."""

        self._transport = transport
        self._provider_code = provider_code
        self._publisher = publisher
        self._feeds = feeds

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibalik ang capability ng RSS adapter."""

        return frozenset({EconomicProviderCapability.NEWS})

    def _parse_item(
        self,
        item: ElementTree.Element,
        feed: RssFeedDefinition,
        retrieved_at: datetime,
    ) -> ProviderNewsRecord:
        """Gawing validated economic news record ang RSS item."""

        headline = required_item_text(item, "title")

        article_url = validate_article_url(
            required_item_text(item, "link"),
            feed.allowed_host,
        )

        published = parse_rss_timestamp(required_item_text(item, "pubDate"))

        published_at = published.value

        if not isinstance(published_at, datetime):
            raise ValueError("An exact publication timestamp is required.")

        if published_at > retrieved_at:
            raise ValueError("Article publication cannot be in the future.")

        article_key = create_article_key(
            provider_code=self._provider_code,
            article_url=article_url,
            published_at=published_at,
            recurring_article_url=feed.recurring_article_url,
        )

        # Panatilihin ang official GUID kung mayroon.
        guid = item.findtext("guid")

        external_id = guid.strip() if guid else None
        external_id = external_id or None

        if external_id is not None and len(external_id) > 255:
            raise ValueError("RSS GUID exceeds storage limit.")

        provenance = EconomicProvenance(
            provider_code=self._provider_code,
            publisher=self._publisher,
            retrieved_at=retrieved_at,
            external_id=external_id,
            source_url=article_url,
            published_at=published,
        )

        # Metadata lamang; hindi kokopyahin ang buong article.
        article = EconomicNewsArticle(
            headline=headline,
            category=feed.category,
            provenance=provenance,
        )

        return ProviderNewsRecord(
            article_key=article_key,
            data=article,
        )

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kumuha ng news records sa requested publication window."""

        if request.capability not in self.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                "RSS adapter only supports news requests."
            )

        warnings = ["RSS feeds cannot guarantee complete historical news coverage."]

        records: dict[str, ProviderNewsRecord] = {}
        conflicting_keys: set[str] = set()

        rejected_count = 0

        for feed in self._feeds:
            response = self._transport.get(
                feed.url,
                expected_media_types=RSS_MEDIA_TYPES,
            )

            items = parse_rss_document(response.body)

            for index, item in enumerate(items, start=1):
                try:
                    record = self._parse_item(
                        item,
                        feed,
                        response.retrieved_at,
                    )

                except (
                    ValueError,
                    TypeError,
                    OverflowError,
                ):
                    rejected_count += 1

                    warnings.append(
                        f"{feed.category.value} RSS item {index} was rejected."
                    )

                    continue

                published_at = record.data.provenance.published_at.value

                if not isinstance(published_at, datetime):
                    rejected_count += 1
                    warnings.append("RSS article publication timestamp unavailable.")
                    continue

                # Half-open range: start inclusive, end exclusive.
                if not (
                    request.requested_start <= published_at < request.requested_end
                ):
                    continue

                if record.article_key in conflicting_keys:
                    rejected_count += 1
                    continue

                existing = records.get(record.article_key)

                if existing is not None:
                    if existing != record:
                        # Huwag basta pumili ng magkaibang content.
                        records.pop(record.article_key)
                        conflicting_keys.add(record.article_key)
                        rejected_count += 2

                        warnings.append("Conflicting RSS article identity detected.")

                    continue

                records[record.article_key] = record

        return EconomicProviderBatch(
            provider_code=self._provider_code,
            request=request,
            coverage=ProviderCoverage.PARTIAL,
            articles=tuple(records[key] for key in sorted(records)),
            rejected_count=rejected_count,
            warnings=tuple(warnings),
        )
