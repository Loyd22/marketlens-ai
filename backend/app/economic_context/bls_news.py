"""BLS official economic news adapter."""

from app.economic_context.bls_calendar import (
    BLS_PROVIDER_CODE,
    BLS_PUBLISHER,
)
from app.economic_context.contracts import (
    EconomicNewsCategory,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.rss_news import (
    RssEconomicNewsAdapter,
    RssFeedDefinition,
)

BLS_NEWS_FEEDS = (
    RssFeedDefinition(
        url="https://www.bls.gov/feed/cpi.rss",
        allowed_host="www.bls.gov",
        category=EconomicNewsCategory.INFLATION,
        recurring_article_url=True,
    ),
    RssFeedDefinition(
        url="https://www.bls.gov/feed/empsit.rss",
        allowed_host="www.bls.gov",
        category=EconomicNewsCategory.EMPLOYMENT,
        recurring_article_url=True,
    ),
)


class BlsNewsAdapter(RssEconomicNewsAdapter):
    """Kumukuha ng official CPI at employment announcements."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Ihanda ang authorized BLS news feeds."""

        super().__init__(
            transport=transport,
            provider_code=BLS_PROVIDER_CODE,
            publisher=BLS_PUBLISHER,
            feeds=BLS_NEWS_FEEDS,
        )
