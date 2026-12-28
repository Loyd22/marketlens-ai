"""Unit tests para sa BLS historical archive discovery."""

from datetime import date, datetime, timezone

import pytest

from app.economic_context.bls_archive import (
    BLS_CPI_ARCHIVE_URL,
    parse_bls_archive_index,
)
from app.economic_context.contracts import (
    EconomicEventType,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)


def _response(html: str) -> EconomicHttpResponse:
    """Gumagawa ng synthetic BLS archive response."""

    return EconomicHttpResponse(
        source_url=BLS_CPI_ARCHIVE_URL,
        retrieved_at=datetime(2027, 5, 1, tzinfo=timezone.utc),
        status_code=200,
        media_type="text/html",
        body=html.encode("utf-8"),
    )


def test_discovers_and_sorts_html_archives() -> None:
    """Sinusuri ang discovery at ordering ng archive links."""

    response = _response(
        """
        <a href="/news.release/archives/cpi_04072027.htm">
            March release
        </a>

        <a href="/news.release/archives/cpi_03172027.htm">
            February release
        </a>
        """
    )

    archive = parse_bls_archive_index(
        response,
        EconomicEventType.CPI_RELEASE,
    )

    assert len(archive.entries) == 2

    assert archive.entries[0].release_date == date(2027, 3, 17)

    assert archive.entries[1].release_date == date(2027, 4, 7)


def test_duplicate_links_are_deduplicated() -> None:
    """Hindi inuulit ang parehong archive link."""

    response = _response(
        """
        <a href="/news.release/archives/cpi_03172027.htm">
            Release
        </a>
        <a href="/news.release/archives/cpi_03172027.htm">
            Duplicate
        </a>
        """
    )

    archive = parse_bls_archive_index(
        response,
        EconomicEventType.CPI_RELEASE,
    )

    assert len(archive.entries) == 1


def test_pdf_only_dates_are_preserved() -> None:
    """Tinutukoy ang releases na PDF lamang ang available."""

    response = _response(
        """
        <a href="/news.release/archives/cpi_03172027.htm">
            HTML
        </a>
        <a href="/news.release/archives/cpi_03172027.pdf">
            PDF
        </a>
        <a href="/news.release/archives/cpi_02102027.pdf">
            PDF only
        </a>
        """
    )

    archive = parse_bls_archive_index(
        response,
        EconomicEventType.CPI_RELEASE,
    )

    assert len(archive.entries) == 1

    assert archive.pdf_only_dates == (date(2027, 2, 10),)


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://www.bls.gov/news.release/archives/cpi_03172027.htm",
        "https://example.com/news.release/archives/cpi_03172027.htm",
        "https://www.bls.gov.evil.example/news.release/archives/cpi_03172027.htm",
        "/news.release/archives/cpi_03172027.htm?extra=1",
        "/news.release/archives/cpi_03172027.htm#fragment",
        "/news.release/archives/empsit_03172027.htm",
    ],
)
def test_unapproved_links_are_ignored(
    unsafe_url: str,
) -> None:
    """Hindi tinatanggap ang unapproved archive URLs."""

    response = _response(
        f"""
        <a href="{unsafe_url}">Unapproved</a>
        <a href="/news.release/archives/cpi_04072027.htm">
            Valid release
        </a>
        """
    )

    archive = parse_bls_archive_index(
        response,
        EconomicEventType.CPI_RELEASE,
    )

    assert len(archive.entries) == 1

    assert archive.entries[0].release_date == date(2027, 4, 7)


def test_invalid_filename_date_is_rejected() -> None:
    """Hindi tinatanggap ang impossible calendar date."""

    response = _response(
        """
        <a href="/news.release/archives/cpi_02312027.htm">
            Invalid date
        </a>
        """
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_archive_index(
            response,
            EconomicEventType.CPI_RELEASE,
        )


def test_unrecognized_archive_page_is_rejected() -> None:
    """Dapat mag-fail kapag walang recognized archive documents."""

    response = _response("<html><body>Unexpected page</body></html>")

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_bls_archive_index(
            response,
            EconomicEventType.CPI_RELEASE,
        )
