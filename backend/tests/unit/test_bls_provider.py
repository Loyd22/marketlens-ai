"""Unit tests para sa BLS provider at observation integration."""

from datetime import datetime, timezone
from unittest.mock import Mock, patch

import pytest

from app.economic_context.bls_archive import (
    BLS_CPI_ARCHIVE_URL,
    BLS_NFP_ARCHIVE_URL,
)
from app.economic_context.bls_news import BlsNewsAdapter
from app.economic_context.bls_observations import (
    BLS_CURRENT_CPI_URL,
    BLS_CURRENT_NFP_TABLE_URL,
    BLS_CURRENT_NFP_URL,
    BlsObservationAdapter,
)
from app.economic_context.bls_provider import (
    BlsEconomicProvider,
)
from app.economic_context.contracts import (
    EconomicEventType,
)
from app.economic_context.exceptions import (
    EconomicProviderTimeoutError,
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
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


def _utc(
    year: int,
    month: int,
    day: int,
) -> datetime:
    """Gumagawa ng UTC datetime para sa provider tests."""

    return datetime(
        year,
        month,
        day,
        tzinfo=timezone.utc,
    )


def _request(
    capability: EconomicProviderCapability = (EconomicProviderCapability.OBSERVATIONS),
    start: datetime | None = None,
    end: datetime | None = None,
) -> EconomicProviderRequest:
    """Gumagawa ng standard economic provider request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=start or _utc(2027, 3, 1),
        requested_end=end or _utc(2027, 4, 1),
    )


def _response(
    url: str,
    html: str,
) -> EconomicHttpResponse:
    """Gumagawa ng deterministic mocked HTTP response."""

    return EconomicHttpResponse(
        source_url=url,
        retrieved_at=_utc(2027, 5, 1),
        status_code=200,
        media_type="text/html",
        body=html.encode("utf-8"),
    )


def _release_html(
    event_type: EconomicEventType,
) -> str:
    """Gumagawa ng synthetic full economic release document."""

    if event_type == EconomicEventType.CPI_RELEASE:
        return """
        <pre>
        Transmission of material in this release is embargoed until
        8:30 a.m. (ET) Wednesday, March 17, 2027
        USDL-27-1234

        CONSUMER PRICE INDEX - FEBRUARY 2027
        </pre>

        <table>
            <tr>
                <th></th>
                <th>
                    Seasonally adjusted changes from preceding month
                </th>
                <th>Un-adjusted 12-mos. ended Feb. 2027</th>
            </tr>
            <tr>
                <th></th>
                <th>Jan. 2027</th>
                <th>Feb. 2027</th>
            </tr>
            <tr>
                <th>All items</th>
                <td>0.2</td>
                <td>0.3</td>
                <td>3.2</td>
            </tr>
            <tr>
                <th>All items less food and energy</th>
                <td>0.3</td>
                <td>0.4</td>
                <td>3.5</td>
            </tr>
        </table>
        """

    return """
    <pre>
    Transmission of material in this news release is embargoed until
    USDL-27-5678
    8:30 a.m. (ET) Friday, March 5, 2027

    THE EMPLOYMENT SITUATION - FEBRUARY 2027
    </pre>

    <table>
        <tr>
            <th>Category</th>
            <th>Dec. 2026</th>
            <th>Jan. 2027(p)</th>
            <th>Feb. 2027(p)</th>
        </tr>
        <tr>
            <th>
                EMPLOYMENT BY SELECTED INDUSTRY
                (Over-the-month change, in thousands)
            </th>
        </tr>
        <tr>
            <th>Total nonfarm</th>
            <td>130</td>
            <td>145</td>
            <td>150</td>
        </tr>
    </table>
    """


def _build_transport() -> Mock:
    """Gumagawa ng provider fixtures na walang network access."""

    transport = Mock(spec=EconomicHttpTransport)

    cpi_archive = "https://www.bls.gov/news.release/archives/cpi_03172027.htm"

    nfp_archive = "https://www.bls.gov/news.release/archives/empsit_03052027.htm"

    responses = {
        BLS_CPI_ARCHIVE_URL: _response(
            BLS_CPI_ARCHIVE_URL,
            f"""
            <a href="/news.release/archives/cpi_02102027.htm">
                Earlier release
            </a>
            <a href="{cpi_archive}">February release</a>
            """,
        ),
        BLS_NFP_ARCHIVE_URL: _response(
            BLS_NFP_ARCHIVE_URL,
            f"""
            <a href="/news.release/archives/empsit_02052027.htm">
                Earlier release
            </a>
            <a href="{nfp_archive}">February release</a>
            """,
        ),
        BLS_CURRENT_CPI_URL: _response(
            BLS_CURRENT_CPI_URL,
            _release_html(EconomicEventType.CPI_RELEASE),
        ),
        BLS_CURRENT_NFP_URL: _response(
            BLS_CURRENT_NFP_URL,
            _release_html(EconomicEventType.NFP_RELEASE).split("<table>")[0],
        ),
        BLS_CURRENT_NFP_TABLE_URL: _response(
            BLS_CURRENT_NFP_TABLE_URL,
            (
                "<table>"
                + _release_html(EconomicEventType.NFP_RELEASE).split("<table>", 1)[1]
            ),
        ),
        cpi_archive: _response(
            cpi_archive,
            _release_html(EconomicEventType.CPI_RELEASE),
        ),
        nfp_archive: _response(
            nfp_archive,
            _release_html(EconomicEventType.NFP_RELEASE),
        ),
    }

    transport.get.side_effect = responses.__getitem__

    return transport


def test_unified_provider_capabilities() -> None:
    """Sinusuri ang lahat ng supported BLS capabilities."""

    provider = BlsEconomicProvider(_build_transport())

    assert provider.code == "bls"

    assert provider.capabilities == frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )


def test_calendar_request_is_delegated() -> None:
    """Ipinapasa ang calendar request sa calendar adapter."""

    provider = BlsEconomicProvider(_build_transport())

    request = _request(EconomicProviderCapability.CALENDAR)

    with patch.object(
        provider._calendar,
        "fetch",
    ) as fetch:
        result = provider.fetch(request)

    fetch.assert_called_once_with(request)

    assert result is fetch.return_value


def test_observation_request_is_delegated() -> None:
    """Ipinapasa ang observations request sa observation adapter."""

    provider = BlsEconomicProvider(_build_transport())

    request = _request()

    with patch.object(
        provider._observations,
        "fetch",
    ) as fetch:
        result = provider.fetch(request)

    fetch.assert_called_once_with(request)

    assert result is fetch.return_value


def test_news_capability_dispatches_to_news_adapter() -> None:
    """Tiyaking napupunta ang news request sa tamang adapter."""

    transport = _build_transport()

    provider = BlsEconomicProvider(transport)

    request = _request(EconomicProviderCapability.NEWS)

    with patch.object(BlsNewsAdapter, "fetch") as mock_fetch:
        result = provider.fetch(request)

        mock_fetch.assert_called_once_with(request)

        assert result is mock_fetch.return_value

    transport.get.assert_not_called()


def test_fetch_prefers_archive_documents() -> None:
    """Hindi inuulit ang release na mayroon nang archive copy."""

    transport = _build_transport()

    provider = BlsEconomicProvider(transport)

    batch = provider.fetch(_request())

    assert len(batch.events) == 2
    assert len(batch.observations) == 9

    assert batch.rejected_count == 0

    assert all(
        "/archives/" in record.data.provenance.source_url for record in batch.events
    )

    called_urls = [call.args[0] for call in transport.get.call_args_list]

    assert BLS_CURRENT_NFP_TABLE_URL not in called_urls

    assert transport.get.call_count == 6


def test_outside_visible_coverage_is_partial() -> None:
    """Sinusuri ang coverage sa labas ng discovered releases."""

    provider = BlsEconomicProvider(_build_transport())

    batch = provider.fetch(_request())

    assert batch.coverage == ProviderCoverage.PARTIAL

    assert any(
        "visible HTML release boundaries" in warning for warning in batch.warnings
    )


def test_excessive_request_window_is_rejected() -> None:
    """Nililimitahan ang historical window bago mag-network request."""

    transport = _build_transport()

    adapter = BlsObservationAdapter(transport)

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        adapter.fetch(
            _request(
                start=_utc(2025, 1, 1),
                end=_utc(2027, 1, 1),
            )
        )

    transport.get.assert_not_called()


def test_current_nfp_separate_table() -> None:
    """Sinusuri ang current NFP release na wala pang archive copy."""

    transport = _build_transport()

    original_resolver = transport.get.side_effect

    def resolve(url: str) -> EconomicHttpResponse:
        """Nagbabalik ng archive na hindi pa updated."""

        if url == BLS_NFP_ARCHIVE_URL:
            return _response(
                url,
                """
                <a href="/news.release/archives/empsit_02052027.htm">
                    Previous release
                </a>
                """,
            )

        return original_resolver(url)

    transport.get.side_effect = resolve

    batch = BlsEconomicProvider(transport).fetch(_request())

    nfp_event = next(
        record.data
        for record in batch.events
        if record.data.event_type == EconomicEventType.NFP_RELEASE
    )

    assert nfp_event.provenance.source_url == BLS_CURRENT_NFP_URL

    nfp_observations = [
        record.data
        for record in batch.observations
        if record.data.event_key == nfp_event.event_key
    ]

    assert len(nfp_observations) == 3

    assert all(
        observation.provenance.source_url == BLS_CURRENT_NFP_TABLE_URL
        for observation in nfp_observations
    )


def test_current_release_change_is_rejected() -> None:
    """Hindi pinagsasama ang documents kapag nagbago ang release."""

    transport = _build_transport()

    original_resolver = transport.get.side_effect

    current_calls = 0

    def resolve(url: str) -> EconomicHttpResponse:
        """Sini-simulate ang update habang kinukuha ang NFP table."""

        nonlocal current_calls

        if url == BLS_NFP_ARCHIVE_URL:
            return _response(
                url,
                """
                <a href="/news.release/archives/empsit_02052027.htm">
                    Previous release
                </a>
                """,
            )

        if url == BLS_CURRENT_NFP_URL:
            current_calls += 1

            if current_calls == 2:
                return _response(
                    url,
                    "<html>Changed release</html>",
                )

        return original_resolver(url)

    transport.get.side_effect = resolve

    with pytest.raises(InvalidEconomicProviderResponseError):
        BlsEconomicProvider(transport).fetch(_request())


def test_transport_failure_is_propagated() -> None:
    """Hindi tinatago ang provider timeout bilang successful batch."""

    transport = _build_transport()

    transport.get.side_effect = EconomicProviderTimeoutError("BLS request timed out")

    with pytest.raises(EconomicProviderTimeoutError):
        BlsEconomicProvider(transport).fetch(_request())
