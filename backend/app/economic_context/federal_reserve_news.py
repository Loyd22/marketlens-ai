"""Federal Reserve official economic news adapter."""

from app.economic_context.contracts import (
    EconomicNewsCategory,
)
from app.economic_context.federal_reserve_calendar import (
    FED_PROVIDER_CODE,
    FED_PUBLISHER,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.rss_news import (
    RssEconomicNewsAdapter,
    RssFeedDefinition,
)

FED_NEWS_FEEDS = (
    RssFeedDefinition(
        url=("https://www.federalreserve.gov/feeds/press_monetary.xml"),
        allowed_host="www.federalreserve.gov",
        category=EconomicNewsCategory.MONETARY_POLICY,
    ),
)


class FederalReserveNewsAdapter(RssEconomicNewsAdapter):
    """Kumukuha ng official monetary policy announcements."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Ihanda ang authorized Federal Reserve news feed."""

        super().__init__(
            transport=transport,
            provider_code=FED_PROVIDER_CODE,
            publisher=FED_PUBLISHER,
            feeds=FED_NEWS_FEEDS,
        )
