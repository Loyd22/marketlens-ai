"""Discovery ng official BLS historical release documents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from app.economic_context.contracts import (
    EconomicEventType,
)
from app.economic_context.exceptions import (
    InvalidEconomicProviderResponseError,
)
from app.economic_context.http_transport import (
    EconomicHttpResponse,
)

BLS_ORIGIN = "https://www.bls.gov"

BLS_CPI_ARCHIVE_URL = "https://www.bls.gov/bls/news-release/cpi.htm"

BLS_NFP_ARCHIVE_URL = "https://www.bls.gov/bls/news-release/empsit.htm"

ARCHIVE_CODES = {
    EconomicEventType.CPI_RELEASE: "cpi",
    EconomicEventType.NFP_RELEASE: "empsit",
}


@dataclass(frozen=True, slots=True)
class BlsArchiveEntry:
    """Kumakatawan sa isang discovered historical release."""

    url: str
    release_date: date


@dataclass(frozen=True, slots=True)
class BlsArchiveIndex:
    """Naglalaman ng available HTML at PDF-only release dates."""

    entries: tuple[BlsArchiveEntry, ...]
    pdf_only_dates: tuple[date, ...]


class _ArchiveLinkParser(HTMLParser):
    """Kinukuha ang hyperlinks mula sa BLS archive index."""

    def __init__(self) -> None:
        """Naghahanda ng hyperlink collection."""

        super().__init__(convert_charrefs=True)

        self.links: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        """Kinukuha ang href ng bawat anchor element."""

        if tag != "a":
            return

        for name, value in attrs:
            if name == "href" and value:
                self.links.append(value)


def _parse_archive_link(
    href: str,
    index_url: str,
    archive_code: str,
) -> tuple[str, date, str] | None:
    """Vina-validate ang official archive URL at filename date."""

    try:
        resolved = urljoin(
            index_url,
            href,
        )

        parsed = urlsplit(resolved)
    except ValueError:
        return None

    # Pinapayagan lamang ang exact official BLS origin.
    if (
        parsed.scheme != "https"
        or parsed.netloc != "www.bls.gov"
        or parsed.query
        or parsed.fragment
    ):
        return None

    pattern = (
        rf"/news\.release/archives/"
        rf"{re.escape(archive_code)}_"
        r"(\d{8})\.(htm|pdf)"
    )

    match = re.fullmatch(
        pattern,
        parsed.path,
        flags=re.IGNORECASE,
    )

    if match is None:
        return None

    try:
        release_date = datetime.strptime(
            match.group(1),
            "%m%d%Y",
        ).date()
    except ValueError as exc:
        raise InvalidEconomicProviderResponseError(
            "Invalid BLS archive filename date"
        ) from exc

    extension = match.group(2).lower()

    canonical_url = f"{BLS_ORIGIN}{parsed.path}"

    return (
        canonical_url,
        release_date,
        extension,
    )


def parse_bls_archive_index(
    response: EconomicHttpResponse,
    event_type: EconomicEventType,
) -> BlsArchiveIndex:
    """Dinidiskubre ang authorized historical BLS documents."""

    archive_code = ARCHIVE_CODES.get(event_type)

    if archive_code is None:
        raise InvalidEconomicProviderResponseError("Unsupported BLS archive type")

    try:
        html = response.body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidEconomicProviderResponseError(
            "BLS archive index is not valid UTF-8"
        ) from exc

    parser = _ArchiveLinkParser()

    parser.feed(html)
    parser.close()

    entries: dict[date, BlsArchiveEntry] = {}

    pdf_dates: set[date] = set()

    for href in parser.links:
        parsed = _parse_archive_link(
            href,
            response.source_url,
            archive_code,
        )

        if parsed is None:
            continue

        url, release_date, extension = parsed

        if extension == "pdf":
            pdf_dates.add(release_date)
            continue

        existing = entries.get(release_date)

        if existing is not None and existing.url != url:
            raise InvalidEconomicProviderResponseError("Conflicting BLS archive links")

        entries[release_date] = BlsArchiveEntry(
            url=url,
            release_date=release_date,
        )

    if not entries and not pdf_dates:
        raise InvalidEconomicProviderResponseError(
            "No recognized BLS archive documents found"
        )

    pdf_only_dates = pdf_dates.difference(entries.keys())

    return BlsArchiveIndex(
        entries=tuple(
            sorted(
                entries.values(),
                key=lambda entry: entry.release_date,
            )
        ),
        pdf_only_dates=tuple(sorted(pdf_only_dates)),
    )
