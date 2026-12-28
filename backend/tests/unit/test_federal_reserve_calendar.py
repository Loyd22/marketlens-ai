"""Unit tests para sa Federal Reserve economic calendar adapter."""

from datetime import date, datetime, timezone
from unittest.mock import Mock

import pytest

from app.economic_context.contracts import (
    EconomicEventStatus,
    EconomicEventType,
    TimestampPrecision,
)
from app.economic_context.event_identity import (
    build_us_fomc_event_key,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
    InvalidEconomicProviderResponseError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.federal_reserve_calendar import (
    FED_CALENDAR_URL,
    FederalReserveCalendarAdapter,
    _local_day_bounds,
    _parse_meeting_dates,
    parse_fomc_calendar,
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
    hour: int = 0,
) -> datetime:
    """Gumagawa ng UTC timestamp para sa tests."""

    return datetime(
        year,
        month,
        day,
        hour,
        tzinfo=timezone.utc,
    )


def _meeting(
    month: str,
    days: str,
    extra: str = "",
) -> str:
    """Gumagawa ng synthetic FOMC meeting row."""

    return f"""
        <div class="row fomc-meeting">
            <div class="fomc-meeting__month">
                {month}
            </div>
            <div class="fomc-meeting__date">
                {days}
            </div>
            <div>
                {extra}
            </div>
        </div>
    """


def _calendar(
    rows: list[str],
) -> str:
    """Gumagawa ng synthetic yearly FOMC calendar."""

    return "<html><body><h4>2027 FOMC Meetings</h4>" + "".join(rows) + "</body></html>"


def _response(
    html: str,
    retrieved_at: datetime | None = None,
) -> EconomicHttpResponse:
    """Gumagawa ng mocked Federal Reserve HTTP response."""

    return EconomicHttpResponse(
        source_url=FED_CALENDAR_URL,
        retrieved_at=(retrieved_at or _utc(2026, 12, 28)),
        status_code=200,
        media_type="text/html",
        body=html.encode("utf-8"),
    )


def _adapter(
    rows: list[str] | None = None,
    retrieved_at: datetime | None = None,
) -> tuple[FederalReserveCalendarAdapter, Mock]:
    """Gumagawa ng calendar adapter na walang network access."""

    if rows is None:
        rows = [
            _meeting("January", "26-27"),
            _meeting("March", "16-17*"),
            _meeting("April", "27-28"),
        ]

    transport = Mock(spec=EconomicHttpTransport)

    transport.get.return_value = _response(
        _calendar(rows),
        retrieved_at,
    )

    return (
        FederalReserveCalendarAdapter(transport),
        transport,
    )


def _request(
    start: datetime | None = None,
    end: datetime | None = None,
    capability: EconomicProviderCapability = (EconomicProviderCapability.CALENDAR),
) -> EconomicProviderRequest:
    """Gumagawa ng Federal Reserve calendar request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=start or _utc(2027, 3, 1),
        requested_end=end or _utc(2027, 4, 1),
    )


def test_fomc_event_keys() -> None:
    """Sinusuri ang separate decision at statement identities."""

    meeting_date = date(2027, 3, 17)

    assert (
        build_us_fomc_event_key(
            EconomicEventType.FED_RATE_DECISION,
            meeting_date,
        )
        == "us:fed_rate_decision:2027-03-17"
    )

    assert (
        build_us_fomc_event_key(
            EconomicEventType.FOMC_STATEMENT,
            meeting_date,
        )
        == "us:fomc_statement:2027-03-17"
    )


def test_invalid_fomc_event_type() -> None:
    """Hindi tinatanggap ang BLS event sa FOMC identity builder."""

    with pytest.raises(InvalidEconomicContractError):
        build_us_fomc_event_key(
            EconomicEventType.CPI_RELEASE,
            date(2027, 3, 17),
        )


@pytest.mark.parametrize(
    ("month", "days", "expected_start", "expected_end"),
    [
        (
            "January",
            "26-27",
            date(2027, 1, 26),
            date(2027, 1, 27),
        ),
        (
            "March",
            "16-17*",
            date(2027, 3, 16),
            date(2027, 3, 17),
        ),
        (
            "Apr/May",
            "30-1",
            date(2027, 4, 30),
            date(2027, 5, 1),
        ),
        (
            "Jan/Feb",
            "31-1",
            date(2027, 1, 31),
            date(2027, 2, 1),
        ),
        (
            "June",
            "15",
            date(2027, 6, 15),
            date(2027, 6, 15),
        ),
    ],
)
def test_meeting_date_normalization(
    month: str,
    days: str,
    expected_start: date,
    expected_end: date,
) -> None:
    """Sinusuri ang single-day at cross-month normalization."""

    assert _parse_meeting_dates(
        2027,
        month,
        days,
    ) == (
        expected_start,
        expected_end,
    )


@pytest.mark.parametrize(
    ("month", "days"),
    [
        ("February", "30-31"),
        ("March", "17-16"),
        ("Unknown", "10-11"),
        ("Jan/Mar", "30-1"),
        ("Dec/Jan", "31-1"),
    ],
)
def test_invalid_meeting_dates(
    month: str,
    days: str,
) -> None:
    """Hindi tinatanggap ang invalid o ambiguous meeting dates."""

    with pytest.raises(ValueError):
        _parse_meeting_dates(
            2027,
            month,
            days,
        )


def test_statement_url_discovery() -> None:
    """Sinusuri ang discovery ng authorized statement document."""

    response = _response(
        _calendar(
            [
                _meeting(
                    "March",
                    "16-17",
                    """
                    <a href="/newsevents/pressreleases/monetary20270317a.htm">
                        HTML
                    </a>
                    """,
                )
            ]
        )
    )

    snapshot = parse_fomc_calendar(response)

    assert snapshot.meetings[0].statement_url == (
        "https://www.federalreserve.gov/newsevents/pressreleases/monetary20270317a.htm"
    )


def test_unapproved_statement_link_is_ignored() -> None:
    """Hindi tinatanggap ang link mula sa unapproved host."""

    response = _response(
        _calendar(
            [
                _meeting(
                    "March",
                    "16-17",
                    """
                    <a href="https://example.com/newsevents/pressreleases/monetary20270317a.htm">
                        Invalid link
                    </a>
                    """,
                )
            ]
        )
    )

    snapshot = parse_fomc_calendar(response)

    assert snapshot.meetings[0].statement_url is None


def test_statement_date_mismatch_is_rejected() -> None:
    """Hindi tinatanggap ang statement link para sa ibang date."""

    response = _response(
        _calendar(
            [
                _meeting(
                    "March",
                    "16-17",
                    """
                    <a href="/newsevents/pressreleases/monetary20270318a.htm">
                        Wrong date
                    </a>
                    """,
                )
            ]
        )
    )

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_calendar(response)


def test_non_policy_meetings_are_excluded() -> None:
    """Hindi isinasama ang strategy meetings at notation votes."""

    response = _response(
        _calendar(
            [
                _meeting("March", "16-17"),
                _meeting(
                    "August",
                    "22 (notation vote)",
                ),
                _meeting(
                    "October",
                    "26-27",
                    "Monetary Policy Strategy Meeting",
                ),
            ]
        )
    )

    snapshot = parse_fomc_calendar(response)

    assert len(snapshot.meetings) == 1

    assert snapshot.rejected_count == 0


def test_date_only_event_normalization() -> None:
    """Sinusuri ang dalawang economic events at timestamp precision."""

    adapter, transport = _adapter()

    batch = adapter.fetch(_request())

    assert batch.provider_code == "federal_reserve"

    assert batch.coverage == ProviderCoverage.COMPLETE

    assert len(batch.events) == 2

    assert {record.data.event_type for record in batch.events} == {
        EconomicEventType.FED_RATE_DECISION,
        EconomicEventType.FOMC_STATEMENT,
    }

    for record in batch.events:
        event = record.data

        assert event.scheduled_at.value == date(2027, 3, 17)

        assert event.scheduled_at.precision == TimestampPrecision.DATE_ONLY

        assert event.status == EconomicEventStatus.SCHEDULED

        assert event.released_at.value is None

        assert event.provenance.published_at.value is None

    transport.get.assert_called_once_with(FED_CALENDAR_URL)


def test_eastern_calendar_day_boundary() -> None:
    """Sinusuri ang timezone-aware local date boundaries."""

    assert _local_day_bounds(date(2027, 1, 27)) == (
        _utc(2027, 1, 27, 5),
        _utc(2027, 1, 28, 5),
    )

    assert _local_day_bounds(date(2027, 3, 17)) == (
        _utc(2027, 3, 17, 4),
        _utc(2027, 3, 18, 4),
    )


def test_date_only_partial_overlap() -> None:
    """Isinasama ang overlapping day ngunit may uncertainty warning."""

    adapter, _ = _adapter()

    batch = adapter.fetch(
        _request(
            start=_utc(2027, 3, 17, 12),
            end=_utc(2027, 3, 17, 16),
        )
    )

    assert len(batch.events) == 2

    assert batch.coverage == ProviderCoverage.PARTIAL

    assert any("date-only precision" in warning for warning in batch.warnings)


def test_nonoverlapping_window_returns_no_events() -> None:
    """Hindi isinasama ang meetings sa labas ng requested window."""

    adapter, _ = _adapter()

    batch = adapter.fetch(
        _request(
            start=_utc(2027, 3, 18, 4),
            end=_utc(2027, 3, 19),
        )
    )

    assert not batch.events


def test_past_calendar_event_is_not_marked_released() -> None:
    """Hindi naghuhula ng release status mula sa lumipas na date."""

    adapter, _ = _adapter(retrieved_at=_utc(2027, 5, 1))

    batch = adapter.fetch(_request())

    assert all(
        record.data.status == EconomicEventStatus.SCHEDULED for record in batch.events
    )


def test_duplicate_meetings_are_deduplicated() -> None:
    """Hindi inuulit ang identical meeting records."""

    adapter, _ = _adapter(
        rows=[
            _meeting("January", "26-27"),
            _meeting("March", "16-17"),
            _meeting("March", "16-17"),
            _meeting("April", "27-28"),
        ]
    )

    batch = adapter.fetch(_request())

    assert len(batch.events) == 2
    assert batch.rejected_count == 0


def test_conflicting_meetings_are_rejected() -> None:
    """Hindi pumipili sa conflicting meeting schedules."""

    adapter, _ = _adapter(
        rows=[
            _meeting("January", "26-27"),
            _meeting("March", "15-17"),
            _meeting("March", "16-17"),
            _meeting("April", "27-28"),
        ]
    )

    batch = adapter.fetch(_request())

    assert not batch.events
    assert batch.rejected_count == 2
    assert batch.coverage == ProviderCoverage.PARTIAL


def test_invalid_calendar_structure_is_rejected() -> None:
    """Dapat mag-fail kapag nagbago ang expected HTML structure."""

    with pytest.raises(InvalidEconomicProviderResponseError):
        parse_fomc_calendar(_response("<html>Unexpected page</html>"))


def test_refresh_does_not_change_version_key() -> None:
    """Hindi gumagawa ng version dahil lamang sa bagong retrieval time."""

    first, _ = _adapter(retrieved_at=_utc(2026, 12, 28))

    second, _ = _adapter(retrieved_at=_utc(2026, 12, 29))

    assert [record.version_key for record in first.fetch(_request()).events] == [
        record.version_key for record in second.fetch(_request()).events
    ]


def test_unsupported_capability_is_rejected() -> None:
    """Hindi gumagamit ng network para sa unsupported request."""

    adapter, transport = _adapter()

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        adapter.fetch(_request(capability=EconomicProviderCapability.OBSERVATIONS))

    transport.get.assert_not_called()
