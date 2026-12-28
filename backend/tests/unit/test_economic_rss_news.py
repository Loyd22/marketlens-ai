"""Unit tests para sa official RSS economic news."""

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from app.economic_context.contracts import (
    EconomicNewsCategory,
    TimestampPrecision,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.federal_reserve_news import (
    FederalReserveNewsAdapter,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
)
from app.economic_context.rss_news import (
    create_article_key,
    parse_rss_document,
    parse_rss_timestamp,
    validate_article_url,
)

# Synthetic fixture lamang; hindi actual Federal Reserve news.
RSS_DOCUMENT = b"""
<rss version="2.0">
    <channel>
        <title>Test Monetary Policy News</title>
        <item>
            <title>Synthetic monetary policy announcement</title>
            <link>https://www.federalreserve.gov/test.htm</link>
            <guid>test-announcement-001</guid>
            <pubDate>Wed, 18 Mar 2026 14:00:00 -0400</pubDate>
        </item>
    </channel>
</rss>
"""


def make_transport(
    body: bytes = RSS_DOCUMENT,
) -> Mock:
    """Gumawa ng mock transport para walang real network request."""

    transport = Mock(spec=EconomicHttpTransport)

    transport.get.return_value = EconomicHttpResponse(
        source_url=("https://www.federalreserve.gov/feeds/press_monetary.xml"),
        retrieved_at=datetime(2026, 3, 19, tzinfo=UTC),
        status_code=200,
        media_type="application/rss+xml",
        body=body,
    )

    return transport


def make_request() -> EconomicProviderRequest:
    """Gumawa ng valid economic news request."""

    return EconomicProviderRequest(
        capability=EconomicProviderCapability.NEWS,
        requested_start=datetime(2026, 3, 18, tzinfo=UTC),
        requested_end=datetime(2026, 3, 19, tzinfo=UTC),
    )


def test_parse_timestamp_normalizes_to_utc() -> None:
    """Tiyaking tama ang timezone conversion."""

    result = parse_rss_timestamp("Wed, 18 Mar 2026 14:00:00 -0400")

    assert result.value == datetime(2026, 3, 18, 18, tzinfo=UTC)

    assert result.precision == TimestampPrecision.SECOND


def test_minute_precision_is_preserved() -> None:
    """Hindi dapat mag-imbento ng second precision."""

    result = parse_rss_timestamp("Wed, 18 Mar 2026 14:00 -0400")

    assert result.precision == TimestampPrecision.MINUTE


@pytest.mark.parametrize(
    "value",
    [
        "",
        "2026-03-18",
        "Wed, 18 Mar 2026 14:00:00",
        "Wed, 18 Mar 2026 14:00:00 -0000",
        "invalid-date",
    ],
)
def test_reject_invalid_timestamp(value: str) -> None:
    """Tiyaking hindi tinatanggap ang ambiguous timestamps."""

    with pytest.raises(ValueError):
        parse_rss_timestamp(value)


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Unauthorized</html>",
        b"<rss>",
        b'<!DOCTYPE rss><rss version="2.0"/>',
        b'<rss version="2.0"></rss>',
    ],
)
def test_reject_invalid_xml(body: bytes) -> None:
    """Pigilan ang invalid at unsafe XML documents."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_rss_document(body)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/article",
        "javascript:alert(1)",
        "https://www.federalreserve.gov.example.com/test",
        "https://user@www.federalreserve.gov/test",
        "https://www.federalreserve.gov:8080/test",
    ],
)
def test_reject_unauthorized_urls(url: str) -> None:
    """Pigilan ang links na hindi galing sa official host."""

    with pytest.raises(ValueError):
        validate_article_url(
            url,
            "www.federalreserve.gov",
        )


def test_article_identity_is_deterministic() -> None:
    """Parehong article ay dapat magkaroon ng parehong key."""

    kwargs = {
        "provider_code": "federal_reserve",
        "article_url": ("https://www.federalreserve.gov/test.htm"),
        "published_at": datetime(2026, 3, 18, tzinfo=UTC),
        "recurring_article_url": False,
    }

    assert create_article_key(**kwargs) == create_article_key(**kwargs)


def test_recurring_url_creates_distinct_identities() -> None:
    """Magkaibang BLS release ay hindi dapat maging duplicate."""

    first = create_article_key(
        provider_code="bls",
        article_url="https://www.bls.gov/test.htm",
        published_at=datetime(2026, 3, 18, tzinfo=UTC),
        recurring_article_url=True,
    )

    second = create_article_key(
        provider_code="bls",
        article_url="https://www.bls.gov/test.htm",
        published_at=datetime(2026, 4, 18, tzinfo=UTC),
        recurring_article_url=True,
    )

    assert first != second


def test_fetch_normalizes_news_article() -> None:
    """Tiyaking kumpleto ang normalized news record."""

    adapter = FederalReserveNewsAdapter(make_transport())

    result = adapter.fetch(make_request())

    assert result.coverage == ProviderCoverage.PARTIAL
    assert result.rejected_count == 0
    assert len(result.articles) == 1

    article = result.articles[0].data

    assert article.category == EconomicNewsCategory.MONETARY_POLICY

    assert article.provenance.provider_code == "federal_reserve"

    assert article.provenance.published_at.value == datetime(
        2026, 3, 18, 18, tzinfo=UTC
    )

    assert article.provenance.retrieved_at == datetime(2026, 3, 19, tzinfo=UTC)

    assert article.provenance.external_id == ("test-announcement-001")


def test_missing_publication_time_is_rejected() -> None:
    """Hindi dapat gamitin ang retrieval time bilang publication time."""

    body = RSS_DOCUMENT.replace(
        b"<pubDate>Wed, 18 Mar 2026 14:00:00 -0400</pubDate>",
        b"",
    )

    adapter = FederalReserveNewsAdapter(make_transport(body))

    result = adapter.fetch(make_request())

    assert result.rejected_count == 1
    assert not result.articles
    assert result.warnings


def test_future_publication_time_is_rejected() -> None:
    """Pigilan ang news na mas bago sa retrieval timestamp."""

    body = RSS_DOCUMENT.replace(
        b"18 Mar 2026",
        b"20 Mar 2026",
    )

    adapter = FederalReserveNewsAdapter(make_transport(body))

    result = adapter.fetch(make_request())

    assert result.rejected_count == 1
    assert not result.articles


def test_exclude_articles_outside_requested_range() -> None:
    """Hindi dapat isama ang article sa labas ng requested window."""

    adapter = FederalReserveNewsAdapter(make_transport())

    request = EconomicProviderRequest(
        capability=EconomicProviderCapability.NEWS,
        requested_start=datetime(2026, 3, 17, tzinfo=UTC),
        requested_end=datetime(2026, 3, 18, tzinfo=UTC),
    )

    result = adapter.fetch(request)

    assert not result.articles
    assert result.rejected_count == 0


def test_reject_unsupported_capability() -> None:
    """News adapter ay hindi para sa economic calendar."""

    transport = make_transport()

    adapter = FederalReserveNewsAdapter(transport)

    request = EconomicProviderRequest(
        capability=EconomicProviderCapability.CALENDAR,
        requested_start=datetime(2026, 3, 18, tzinfo=UTC),
        requested_end=datetime(2026, 3, 19, tzinfo=UTC),
    )

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        adapter.fetch(request)

    transport.get.assert_not_called()
