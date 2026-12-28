"""Unit tests para sa BLS economic calendar adapter."""

from datetime import date, datetime, timezone
from unittest.mock import Mock

import pytest

from app.economic_context.bls_calendar import (
    BLS_CPI_CALENDAR_URL,
    BLS_NFP_CALENDAR_URL,
    BlsCalendarAdapter,
    _parse_scheduled_at,
)
from app.economic_context.contracts import (
    EconomicEventStatus,
    EconomicEventType,
    TimestampPrecision,
)
from app.economic_context.event_identity import (
    build_us_monthly_event_key,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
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

CPI_ROWS = [
    ("January 2027", "Feb. 10, 2027", "08:30 AM"),
    ("February 2027", "Mar. 17, 2027", "08:30 AM"),
    ("March 2027", "Apr. 14, 2027", "08:30 AM"),
]

NFP_ROWS = [
    ("January 2027", "Feb. 05, 2027", "08:30 AM"),
    ("February 2027", "Mar. 05, 2027", "08:30 AM"),
    ("March 2027", "Apr. 02, 2027", "08:30 AM"),
]


def _utc(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
) -> datetime:
    """Gumagawa ng UTC datetime para sa tests."""

    return datetime(
        year,
        month,
        day,
        hour,
        minute,
        tzinfo=timezone.utc,
    )


def _build_html(
    rows: list[tuple[str, ...]],
) -> bytes:
    """Gumagawa ng synthetic BLS calendar HTML."""

    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )

    return f"""
        <html>
            <body>
                <table>
                    <tr>
                        <th>Reference Month</th>
                        <th>Release Date</th>
                        <th>Release Time</th>
                    </tr>
                    {body}
                </table>
            </body>
        </html>
    """.encode("utf-8")


def _build_response(
    url: str,
    body: bytes,
    retrieved_at: datetime,
) -> EconomicHttpResponse:
    """Gumagawa ng mocked HTTP response."""

    return EconomicHttpResponse(
        source_url=url,
        retrieved_at=retrieved_at,
        status_code=200,
        media_type="text/html",
        body=body,
    )


def _build_adapter(
    cpi_rows: list[tuple[str, ...]] | None = None,
    nfp_rows: list[tuple[str, ...]] | None = None,
    retrieved_at: datetime | None = None,
) -> tuple[BlsCalendarAdapter, Mock]:
    """Gumagawa ng adapter na walang totoong network requests."""

    transport = Mock(spec=EconomicHttpTransport)

    if retrieved_at is None:
        retrieved_at = _utc(2027, 5, 1)

    responses = {
        BLS_CPI_CALENDAR_URL: _build_response(
            BLS_CPI_CALENDAR_URL,
            _build_html(CPI_ROWS if cpi_rows is None else cpi_rows),
            retrieved_at,
        ),
        BLS_NFP_CALENDAR_URL: _build_response(
            BLS_NFP_CALENDAR_URL,
            _build_html(NFP_ROWS if nfp_rows is None else nfp_rows),
            retrieved_at,
        ),
    }

    transport.get.side_effect = responses.__getitem__

    return BlsCalendarAdapter(transport), transport


def _request(
    start: datetime | None = None,
    end: datetime | None = None,
    capability: EconomicProviderCapability = (EconomicProviderCapability.CALENDAR),
) -> EconomicProviderRequest:
    """Gumagawa ng standard calendar request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=start or _utc(2027, 3, 1),
        requested_end=end or _utc(2027, 4, 1),
    )


def test_provider_identity_and_capabilities() -> None:
    """Sinusuri ang provider code at supported capability."""

    adapter, _ = _build_adapter()

    assert adapter.code == "bls"

    assert adapter.capabilities == frozenset({EconomicProviderCapability.CALENDAR})


@pytest.mark.parametrize(
    ("release_date", "expected"),
    [
        ("Feb. 10, 2027", _utc(2027, 2, 10, 13, 30)),
        ("Apr. 14, 2027", _utc(2027, 4, 14, 12, 30)),
        ("Sept. 10, 2027", _utc(2027, 9, 10, 12, 30)),
    ],
)
def test_eastern_time_conversion(
    release_date: str,
    expected: datetime,
) -> None:
    """Sinusuri ang UTC conversion at daylight saving time."""

    assert (
        _parse_scheduled_at(
            release_date,
            "08:30 AM",
        )
        == expected
    )


def test_ambiguous_dst_time_is_rejected() -> None:
    """Hindi hinuhulaan ang ambiguous daylight saving time."""

    with pytest.raises(ValueError):
        _parse_scheduled_at(
            "Nov. 07, 2027",
            "01:30 AM",
        )


def test_monthly_event_identity() -> None:
    """Sinusuri ang permanenteng event key."""

    assert (
        build_us_monthly_event_key(
            EconomicEventType.CPI_RELEASE,
            date(2027, 2, 1),
        )
        == "us:cpi_release:2027-02"
    )

    assert (
        build_us_monthly_event_key(
            EconomicEventType.NFP_RELEASE,
            date(2027, 2, 1),
        )
        == "us:nfp_release:2027-02"
    )


def test_invalid_reference_period_is_rejected() -> None:
    """Hindi tinatanggap ang date na hindi month-start."""

    with pytest.raises(InvalidEconomicContractError):
        build_us_monthly_event_key(
            EconomicEventType.CPI_RELEASE,
            date(2027, 2, 15),
        )


def test_fetch_normalizes_cpi_and_nfp() -> None:
    """Sinusuri ang normalization ng parehong schedules."""

    adapter, transport = _build_adapter()

    batch = adapter.fetch(_request())

    assert batch.provider_code == "bls"
    assert batch.coverage == ProviderCoverage.COMPLETE
    assert batch.rejected_count == 0

    assert len(batch.events) == 2
    assert not batch.observations
    assert not batch.articles

    event_types = {record.data.event_type for record in batch.events}

    assert event_types == {
        EconomicEventType.CPI_RELEASE,
        EconomicEventType.NFP_RELEASE,
    }

    assert transport.get.call_count == 2


def test_provenance_and_release_status() -> None:
    """Sinusuri ang provenance at unknown publication time."""

    retrieved_at = _utc(2027, 5, 1)

    adapter, _ = _build_adapter(retrieved_at=retrieved_at)

    batch = adapter.fetch(_request())

    for record in batch.events:
        event = record.data

        assert event.status == EconomicEventStatus.SCHEDULED

        assert event.scheduled_at.precision == TimestampPrecision.MINUTE

        assert event.released_at.value is None

        assert event.provenance.published_at.precision == TimestampPrecision.UNKNOWN

        assert event.provenance.retrieved_at == retrieved_at

        assert event.provenance.source_url in {
            BLS_CPI_CALENDAR_URL,
            BLS_NFP_CALENDAR_URL,
        }

        assert event.provenance.external_id is None

        assert event.provenance.source_version is None


def test_requested_window_is_half_open() -> None:
    """Kasama ang start time ngunit hindi ang end time."""

    adapter, _ = _build_adapter()

    batch = adapter.fetch(
        _request(
            start=_utc(2027, 3, 5, 13, 30),
            end=_utc(2027, 3, 17, 12, 30),
        )
    )

    assert len(batch.events) == 1

    assert batch.events[0].data.event_type == EconomicEventType.NFP_RELEASE


def test_version_key_ignores_retrieval_time() -> None:
    """Hindi gumagawa ng bagong version sa ordinaryong refresh."""

    first, _ = _build_adapter(retrieved_at=_utc(2027, 4, 15))

    second, _ = _build_adapter(retrieved_at=_utc(2027, 4, 16))

    first_batch = first.fetch(_request())
    second_batch = second.fetch(_request())

    assert [record.version_key for record in first_batch.events] == [
        record.version_key for record in second_batch.events
    ]


def test_schedule_revision_changes_version_only() -> None:
    """Pareho ang event identity kahit nagbago ang schedule."""

    revised_rows = list(CPI_ROWS)

    revised_rows[1] = (
        "February 2027",
        "Mar. 18, 2027",
        "08:30 AM",
    )

    original, _ = _build_adapter()

    revised, _ = _build_adapter(cpi_rows=revised_rows)

    original_cpi = next(
        record
        for record in original.fetch(_request()).events
        if record.data.event_type == EconomicEventType.CPI_RELEASE
    )

    revised_cpi = next(
        record
        for record in revised.fetch(_request()).events
        if record.data.event_type == EconomicEventType.CPI_RELEASE
    )

    assert original_cpi.data.event_key == revised_cpi.data.event_key

    assert original_cpi.version_key != revised_cpi.version_key


def test_duplicate_rows_are_deduplicated() -> None:
    """Hindi inuulit ang identical economic calendar rows."""

    adapter, _ = _build_adapter(cpi_rows=[*CPI_ROWS, CPI_ROWS[1]])

    batch = adapter.fetch(_request())

    assert len(batch.events) == 2
    assert batch.rejected_count == 0


def test_conflicting_rows_are_rejected() -> None:
    """Hindi pumipili sa conflicting schedules ng parehong event."""

    adapter, _ = _build_adapter(
        cpi_rows=[
            *CPI_ROWS,
            (
                "February 2027",
                "Mar. 18, 2027",
                "08:30 AM",
            ),
        ]
    )

    batch = adapter.fetch(_request())

    assert batch.coverage == ProviderCoverage.PARTIAL
    assert batch.rejected_count == 2

    assert len(batch.events) == 1

    assert batch.events[0].data.event_type == EconomicEventType.NFP_RELEASE


@pytest.mark.parametrize(
    "invalid_row",
    [
        ("February 2027", "Invalid date", "08:30 AM"),
        ("February 2027", "Mar. 17, 2027", ""),
        ("February 2027", "Mar. 17, 2027", "25:30 AM"),
        ("February 2027", "Feb. 17, 2027", "08:30 AM"),
        ("Unknown 2027", "Mar. 17, 2027", "08:30 AM"),
    ],
)
def test_invalid_rows_are_rejected(
    invalid_row: tuple[str, ...],
) -> None:
    """Sinusuri ang malformed calendar records."""

    adapter, _ = _build_adapter(
        cpi_rows=[
            CPI_ROWS[0],
            invalid_row,
            CPI_ROWS[2],
        ]
    )

    batch = adapter.fetch(_request())

    assert batch.coverage == ProviderCoverage.PARTIAL
    assert batch.rejected_count == 1
    assert batch.warnings


def test_missing_reference_month_marks_partial() -> None:
    """Hindi complete kapag may nawawalang reference month."""

    adapter, _ = _build_adapter(
        cpi_rows=[
            CPI_ROWS[0],
            CPI_ROWS[2],
        ]
    )

    batch = adapter.fetch(_request())

    assert batch.coverage == ProviderCoverage.PARTIAL

    assert any("missing reference months" in warning for warning in batch.warnings)


def test_outside_visible_coverage_marks_partial() -> None:
    """Hindi ina-assume ang coverage sa labas ng source calendar."""

    adapter, _ = _build_adapter()

    batch = adapter.fetch(
        _request(
            start=_utc(2026, 1, 1),
            end=_utc(2026, 2, 1),
        )
    )

    assert not batch.events
    assert batch.coverage == ProviderCoverage.PARTIAL
    assert batch.warnings


def test_missing_calendar_table_is_rejected() -> None:
    """Dapat mag-fail kapag nagbago ang expected HTML structure."""

    transport = Mock(spec=EconomicHttpTransport)

    transport.get.return_value = _build_response(
        BLS_CPI_CALENDAR_URL,
        b"<html><body>Unexpected page</body></html>",
        _utc(2027, 5, 1),
    )

    adapter = BlsCalendarAdapter(transport)

    with pytest.raises(InvalidEconomicProviderResponseError):
        adapter.fetch(_request())


def test_empty_calendar_is_rejected() -> None:
    """Hindi tinatanggap ang calendar na walang schedule rows."""

    adapter, _ = _build_adapter(cpi_rows=[])

    with pytest.raises(InvalidEconomicProviderResponseError):
        adapter.fetch(_request())


def test_unsupported_capability_is_rejected() -> None:
    """Hindi gumagamit ng network para sa unsupported request."""

    adapter, transport = _build_adapter()

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        adapter.fetch(_request(capability=EconomicProviderCapability.OBSERVATIONS))

    transport.get.assert_not_called()
