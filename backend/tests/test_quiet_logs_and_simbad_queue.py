"""
SIMBAD queue rotation, circuit breaker and per-cycle warning, and the log
levels for transient Fink LSST failures.

No network, no database: a fake clock, fake SIMBAD hosts and fake HTTP.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import requests
from astropy.table import Table
from astroquery.exceptions import TableParseError
from pyvo.dal.exceptions import DALFormatError, DALQueryError, DALServiceError
from sqlalchemy.dialects import postgresql

import app.enrichment.crossmatch as xm
import app.ingestion.scheduler as sched
from app.enrichment.crossmatch import EnrichmentService
from app.ingestion.lsst_service import (
    LSST_TAGS,
    PAGE_SIZE,
    LsstFinkIngestionService,
)
from app.models.models import Object

CDS = "simbad.cds.unistra.fr"
HARVARD = "simbad.harvard.edu"
HOUR = 3600.0


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeSimbad:
    """Stands in for _query_simbad_host. `behaviour[host]` is an exception to
    raise, a match dict, or None for "answered, no match"."""

    def __init__(self, **behaviour):
        self.behaviour = {CDS: behaviour.get("cds"), HARVARD: behaviour.get("harvard")}
        self.calls = []

    def set_all(self, value):
        self.behaviour = {CDS: value, HARVARD: value}

    def __call__(self, host, ra, dec, radius):
        self.calls.append(host)
        value = self.behaviour[host]
        if isinstance(value, BaseException):
            raise value
        return value


def _unavailable(cause):
    exc = xm.SimbadUnavailable(f"{type(cause).__name__}: {cause}")
    exc.__cause__ = cause
    return exc


DOWN = _unavailable(requests.ReadTimeout("read timed out"))
MATCH = {"name": "M31", "otype": "Galaxy", "distance_arcsec": 1.0}


def _objs(n):
    return [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(n)]


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(clock, monkeypatch):
    service = EnrichmentService(clock=clock)
    service._simbad_hosts = lambda: [CDS, HARVARD]
    service.fake = FakeSimbad()
    service._query_simbad_host = service.fake
    monkeypatch.setattr(xm, "SIMBAD_RATE_LIMIT_SECONDS", 0)
    return service


async def _run(service, objects):
    return await service.enrich_batch(AsyncMock(), objects)


# --- queue rotation ---------------------------------------------------------

@pytest.mark.asyncio
async def test_a_failed_object_is_skipped_for_six_hours_and_tried_again_after(svc, clock):
    svc.fake.set_all(DOWN)
    await _run(svc, _objs(1))
    assert svc.recently_failed_oids() == {"SN0"}

    svc.fake.set_all(None)
    svc.fake.calls.clear()
    clock.now += 6 * HOUR - 1
    assert await _run(svc, _objs(1)) == 0
    assert svc.fake.calls == []

    clock.now += 1
    assert svc.recently_failed_oids() == set()
    assert await _run(svc, _objs(1)) == 1
    assert svc.fake.calls == [CDS]


@pytest.mark.asyncio
async def test_the_next_batch_moves_on_to_objects_behind_the_failed_ones(svc, clock):
    svc.fake.set_all(DOWN)
    await _run(svc, _objs(6))
    assert svc.recently_failed_oids() == {"SN0", "SN1", "SN2"}

    clock.now += HOUR  # pause over
    tried = []

    def answer(host, ra, dec, radius):
        tried.append(ra)
        return None

    svc._query_simbad_host = answer
    objects = [Object(oid=f"SN{i}", ra=float(i), dec=2.0, classification="SNIa") for i in range(6)]
    await _run(svc, objects)
    assert tried == [3.0, 4.0, 5.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [MATCH, None], ids=["match", "no-match"])
async def test_an_object_simbad_answered_for_is_never_skipped(svc, answer):
    svc.fake.set_all(answer)
    for _ in range(3):
        assert await _run(svc, _objs(2)) == 2
        assert svc.recently_failed_oids() == set()
    assert len(svc.fake.calls) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [MATCH, None], ids=["match", "no-match"])
async def test_an_object_the_mirror_answered_for_is_not_recorded(svc, answer):
    svc.fake.behaviour = {CDS: DOWN, HARVARD: answer}
    assert await _run(svc, _objs(1)) == 1
    assert svc.fake.calls == [CDS, HARVARD]
    assert svc.recently_failed_oids() == set()


@pytest.mark.asyncio
async def test_rows_that_cannot_be_read_are_an_answer_and_are_not_recorded(svc):
    svc.fake.set_all(xm.SimbadUnreadable("KeyError: 'main_id'"))
    assert await _run(svc, _objs(5)) == 0
    assert svc.recently_failed_oids() == set()
    assert svc.simbad_paused()  # still counts toward the 3-failure stop


def test_a_failure_after_simbad_returned_rows_is_unreadable_not_unavailable():
    result = Table(rows=[("Star",)], names=("otype",))  # no main_id column
    client = MagicMock()
    client.query_region.return_value = result
    with patch.object(xm, "_simbad_client", return_value=client):
        with pytest.raises(xm.SimbadUnreadable):
            EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0)


def test_a_failure_before_simbad_answered_is_plain_unavailable():
    client = MagicMock()
    client.query_region.side_effect = DALQueryError("TAP service too busy")
    with patch.object(xm, "_simbad_client", return_value=client):
        with pytest.raises(xm.SimbadUnavailable) as info:
            EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0)
    assert type(info.value) is xm.SimbadUnavailable


@pytest.mark.asyncio
async def test_a_call_cut_off_by_the_per_call_timeout_is_recorded(svc, monkeypatch):
    async def never_returns(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(xm.asyncio, "to_thread", never_returns)
    monkeypatch.setattr(xm, "SIMBAD_CALL_TIMEOUT_SECONDS", 0.02)
    await _run(svc, _objs(1))
    assert svc.recently_failed_oids() == {"SN0"}


@pytest.mark.asyncio
async def test_objects_not_reached_before_the_stop_are_not_recorded(svc):
    svc.fake.set_all(DOWN)
    await _run(svc, _objs(20))
    assert svc.recently_failed_oids() == {"SN0", "SN1", "SN2"}


def test_the_record_never_exceeds_5000_and_drops_the_oldest_first(clock):
    service = EnrichmentService(clock=clock)
    assert xm.SIMBAD_FAILED_MAX_ENTRIES == 5000
    for i in range(5300):
        clock.now += 1
        service._record_failure(f"o{i}")
        assert len(service._failed) <= 5000
    assert service.recently_failed_oids() == {f"o{i}" for i in range(300, 5300)}


def test_failing_again_makes_an_entry_the_newest(clock, monkeypatch):
    monkeypatch.setattr(xm, "SIMBAD_FAILED_MAX_ENTRIES", 2)
    service = EnrichmentService(clock=clock)
    for oid in ["a", "b", "a", "c"]:
        clock.now += 1
        service._record_failure(oid)
    assert service.recently_failed_oids() == {"a", "c"}


# --- circuit breaker --------------------------------------------------------

@pytest.mark.asyncio
async def test_after_a_three_failure_stop_the_step_is_skipped_for_60_minutes(svc, clock, caplog):
    svc.fake.set_all(DOWN)
    with caplog.at_level(logging.INFO, logger=xm.__name__):
        await _run(svc, _objs(10))
    paused = [r for r in caplog.records if "paused until" in r.message]
    assert [r.levelno for r in paused] == [logging.INFO]
    assert "UTC" in paused[0].message

    svc.fake.set_all(None)
    svc.fake.calls.clear()
    caplog.clear()
    fresh = [Object(oid="NEW", ra=1.0, dec=2.0, classification="SNIa")]
    with caplog.at_level(logging.INFO, logger=xm.__name__):
        for elapsed in (15 * 60, 30 * 60, 45 * 60, HOUR - 1):
            clock.now = 1000.0 + elapsed
            assert await _run(svc, fresh) == 0
    assert svc.fake.calls == []
    assert caplog.records == []  # the pause is announced once, not per cycle

    clock.now = 1000.0 + HOUR
    assert await _run(svc, fresh) == 1
    assert svc.fake.calls == [CDS]


@pytest.mark.asyncio
async def test_failures_short_of_the_stop_do_not_pause_the_step(svc):
    svc.fake.set_all(DOWN)
    await _run(svc, _objs(2))
    assert not svc.simbad_paused()


# --- the scheduler picks the batch ------------------------------------------

@pytest.fixture
def cycle(monkeypatch, clock):
    service = EnrichmentService(clock=clock)
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute.return_value = result
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(sched, "async_session", factory)
    monkeypatch.setattr(sched, "enrichment_service", service)
    monkeypatch.setattr(sched.tns_service, "ingest_from_daily_csv", AsyncMock(return_value=0))
    monkeypatch.setattr(sched.alerce_service, "ingest_recent", AsyncMock(return_value=0))
    return service, session


def _sql(session):
    statement = session.execute.await_args.args[0]
    return str(statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    ))


@pytest.mark.asyncio
async def test_the_query_is_unchanged_when_nothing_has_failed(cycle):
    _service, session = cycle
    await sched.run_ingestion_cycle()
    assert "NOT IN" not in _sql(session)
    assert "LIMIT 50" in _sql(session)


@pytest.mark.asyncio
async def test_recently_failed_objects_are_excluded_before_the_limit(cycle):
    service, session = cycle
    service._record_failure("SN_stuck")
    await sched.run_ingestion_cycle()
    sql = _sql(session)
    assert "NOT IN ('SN_stuck')" in sql
    assert sql.index("NOT IN") < sql.index("LIMIT 50")


@pytest.mark.asyncio
async def test_a_paused_step_does_not_even_select_a_batch(cycle):
    service, session = cycle
    service._pause()
    await sched.run_ingestion_cycle()
    session.execute.assert_not_called()


# --- one warning per cycle --------------------------------------------------

def _warnings(caplog):
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.asyncio
async def test_a_cycle_with_many_failures_logs_exactly_one_warning(svc, caplog):
    """Failures interleaved with answers, so the 3-in-a-row stop never fires."""
    n = {"calls": 0}

    def flaky(host, ra, dec, radius):
        n["calls"] += 1
        if n["calls"] % 3 == 0:
            return None
        raise DOWN

    svc._query_simbad_host = flaky
    with caplog.at_level(logging.DEBUG, logger=xm.__name__):
        await _run(svc, _objs(30))

    failed = sum(1 for _ in svc._lookup_failures)
    assert failed > 15
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert f"{failed} lookups failed" in warnings[0].message
    assert "\n" not in warnings[0].message


@pytest.mark.asyncio
async def test_the_warning_names_hosts_error_classes_and_the_skipped_count(svc, caplog):
    svc._record_failure("SN_old_1")
    svc._record_failure("SN_old_2")
    svc.fake.behaviour = {
        CDS: _unavailable(requests.ReadTimeout("timed out")),
        HARVARD: _unavailable(DALQueryError("TAP service too busy")),
    }
    with caplog.at_level(logging.WARNING):
        await _run(svc, _objs(10))

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    message = warnings[0].message
    assert f"{CDS}: 1 ReadTimeout" in message
    assert f"{HARVARD}: 3 DALQueryError busy" in message
    assert "4 lookups failed" in message
    assert "2 objects skipped as recently failed" in message
    assert f"switched to {HARVARD}" in message
    assert "failed 3 times in a row" in message


@pytest.mark.asyncio
async def test_a_good_cycle_logs_no_warning(svc, caplog):
    svc.fake.set_all(None)
    with caplog.at_level(logging.DEBUG, logger=xm.__name__):
        await _run(svc, _objs(5))
    assert _warnings(caplog) == []


@pytest.mark.asyncio
async def test_failures_and_a_spent_budget_still_make_one_warning(svc, caplog, monkeypatch):
    ticks = iter([0.0, 1.0, xm.SIMBAD_STEP_BUDGET_SECONDS + 1])
    monkeypatch.setattr(xm, "time", MagicMock(monotonic=lambda: next(ticks)))
    svc.fake.set_all(DOWN)
    with caplog.at_level(logging.WARNING):
        await _run(svc, _objs(10))
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "2 lookups failed" in warnings[0].message
    assert "step budget (300s) spent with 9 objects left" in warnings[0].message


@pytest.mark.parametrize(
    "exc, expected",
    [
        (_unavailable(requests.ReadTimeout("x")), "ReadTimeout"),
        (_unavailable(requests.ConnectTimeout("x")), "ConnectTimeout"),
        (_unavailable(DALServiceError("HTTPSConnectionPool: Read timed out.")), "ReadTimeout"),
        (_unavailable(DALQueryError("TAP service too busy")), "DALQueryError busy"),
        (_unavailable(DALQueryError("syntax error")), "DALQueryError"),
        (xm.SimbadUnavailable("down"), "SimbadUnavailable"),
    ],
)
def test_error_class_labels(exc, expected):
    assert xm._error_class(exc) == expected


def test_a_timeout_wrapped_by_pyvo_is_labelled_as_the_timeout():
    try:
        try:
            raise requests.ReadTimeout("slow")
        except requests.ReadTimeout:
            raise DALServiceError("Unable to access the capabilities endpoint")
    except DALServiceError as wrapped:
        assert xm._error_class(_unavailable(wrapped)) == "ReadTimeout"


# --- expected upstream trouble vs. a bug on our side ------------------------

def _with_client(service, query_region):
    """Run the real _query_simbad_host against a fake astroquery client."""
    del service._query_simbad_host
    client = MagicMock()
    client.query_region.side_effect = query_region
    return patch.object(xm, "_simbad_client", return_value=client), client


@pytest.mark.asyncio
async def test_an_attribute_error_logs_one_error_with_traceback_and_counts_to_the_stop(
    svc, caplog
):
    def broken(*_args, **_kwargs):
        raise AttributeError("'NoneType' object has no attribute 'query'")

    patcher, client = _with_client(svc, broken)
    with patcher, caplog.at_level(logging.WARNING):
        assert await _run(svc, _objs(10)) == 0

    records = _warnings(caplog)
    assert [r.levelno for r in records] == [logging.ERROR]
    exc_type, _exc, tb = records[0].exc_info
    assert exc_type is AttributeError
    assert tb is not None
    assert "in broken" in logging.Formatter().formatException(records[0].exc_info)
    assert "failed 3 times in a row" in records[0].message
    assert "\n" not in records[0].message
    # Same calls, pause and skip list as for an outage.
    assert client.query_region.call_count == 4
    assert svc.simbad_paused()
    assert svc.recently_failed_oids() == {"SN0", "SN1", "SN2"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        DALQueryError("TAP service too busy"),
        DALServiceError("503 Service Unavailable"),
        requests.ReadTimeout("read timed out"),
        requests.ConnectionError("refused"),
        TimeoutError("slow"),
    ],
    ids=["busy", "service-error", "read-timeout", "connection", "timeout"],
)
async def test_upstream_trouble_stays_at_warning(svc, caplog, exc):
    patcher, _client = _with_client(svc, exc)
    with patcher, caplog.at_level(logging.WARNING):
        await _run(svc, _objs(10))
    records = _warnings(caplog)
    assert [r.levelno for r in records] == [logging.WARNING]
    assert not records[0].exc_info


@pytest.mark.asyncio
async def test_the_per_call_timeout_stays_at_warning(svc, caplog, monkeypatch):
    async def never_returns(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(xm.asyncio, "to_thread", never_returns)
    monkeypatch.setattr(xm, "SIMBAD_CALL_TIMEOUT_SECONDS", 0.02)
    with caplog.at_level(logging.WARNING):
        await _run(svc, _objs(1))
    assert [r.levelno for r in _warnings(caplog)] == [logging.WARNING]


@pytest.mark.asyncio
async def test_one_unexpected_failure_among_expected_ones_raises_the_cycle_to_error(svc, caplog):
    svc.fake.behaviour = {
        CDS: _unavailable(DALQueryError("TAP service too busy")),
        HARVARD: _unavailable(KeyError("first")),
    }
    with caplog.at_level(logging.WARNING):
        await _run(svc, _objs(10))
    records = _warnings(caplog)
    assert [r.levelno for r in records] == [logging.ERROR]
    assert records[0].exc_info[1] is svc.fake.behaviour[HARVARD].__cause__


@pytest.mark.parametrize(
    "cause, unexpected",
    [
        (AttributeError("x"), True),
        (TypeError("x"), True),
        (KeyError("x"), True),
        (ValueError("x"), True),
        (DALQueryError("TAP service too busy"), False),
        (DALServiceError("x"), False),
        (DALFormatError(reason="unreadable VOTable"), False),
        (TableParseError("unreadable"), False),
        (requests.ConnectTimeout("x"), False),
        (ConnectionResetError("x"), False),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, BaseException) else "",
)
def test_failure_classification(cause, unexpected):
    assert (xm._unexpected_cause(_unavailable(cause)) is cause) is unexpected


# --- Fink LSST log levels ---------------------------------------------------

@pytest.fixture
def no_backoff(monkeypatch):
    async def _asleep(_s):
        return None
    monkeypatch.setattr("asyncio.sleep", _asleep)


def _always(monkeypatch, outcome):
    async def get(self, url, **kw):
        if isinstance(outcome, BaseException):
            raise outcome
        return httpx.Response(outcome, text="body", request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [502, 503, 504, httpx.ReadTimeout(""), httpx.ConnectTimeout("")],
    ids=["502", "503", "504", "read-timeout", "connect-timeout"],
)
async def test_a_transient_lsst_failure_logs_warning_not_error(
    outcome, no_backoff, monkeypatch, caplog
):
    _always(monkeypatch, outcome)
    with caplog.at_level(logging.WARNING):
        assert await LsstFinkIngestionService()._fetch_page("in_tns", "s", "e") is None
    gave_up = [r for r in caplog.records if "Giving up on LSST tag" in r.message]
    assert [r.levelno for r in gave_up] == [logging.WARNING]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403, 404, 422, 500])
async def test_any_other_lsst_status_still_logs_error(status, no_backoff, monkeypatch, caplog):
    _always(monkeypatch, status)
    with caplog.at_level(logging.WARNING):
        assert await LsstFinkIngestionService()._fetch_page("in_tns", "s", "e") is None
    assert [r.levelno for r in caplog.records] == [logging.ERROR]


@pytest.mark.asyncio
async def test_a_non_timeout_transport_failure_still_logs_error(no_backoff, monkeypatch, caplog):
    _always(monkeypatch, httpx.ConnectError("refused"))
    with caplog.at_level(logging.WARNING):
        assert await LsstFinkIngestionService()._fetch_page("in_tns", "s", "e") is None
    gave_up = [r for r in caplog.records if "Giving up on LSST tag" in r.message]
    assert [r.levelno for r in gave_up] == [logging.ERROR]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome, attempts",
    [(httpx.DecodingError("garbled"), 1), (504, 3), (httpx.ReadTimeout(""), 3)],
    ids=["immediate", "three-504s", "three-timeouts"],
)
async def test_giving_up_reports_the_attempts_actually_made(
    outcome, attempts, no_backoff, monkeypatch, caplog
):
    _always(monkeypatch, outcome)
    with caplog.at_level(logging.WARNING):
        assert await LsstFinkIngestionService()._fetch_page("in_tns", "s", "e") is None
    gave_up = [r.message for r in caplog.records if "Giving up on LSST tag" in r.message]
    assert len(gave_up) == 1
    assert f"after {attempts} attempt(s)" in gave_up[0]


@pytest.mark.asyncio
async def test_bad_json_still_logs_error(no_backoff, monkeypatch, caplog):
    _always(monkeypatch, 200)  # body is not JSON
    with caplog.at_level(logging.WARNING):
        assert await LsstFinkIngestionService()._fetch_page("in_tns", "s", "e") is None
    assert [r.levelno for r in caplog.records] == [logging.ERROR]


@pytest.mark.asyncio
async def test_a_502_on_a_cluster_follow_up_logs_warning_not_error(monkeypatch, caplog):
    service = LsstFinkIngestionService()
    page = [{"r:midpointMjdTai": 61235.375} for _ in range(PAGE_SIZE)]

    async def fetch_page(tag, start, stop, n=PAGE_SIZE):
        if n == PAGE_SIZE:
            return page
        service._last_failure_transient = True
        return None

    monkeypatch.setattr(service, "_fetch_page", fetch_page)
    now = datetime.now(timezone.utc)
    with caplog.at_level(logging.WARNING):
        _alerts, exhausted, _ = await service._fetch_tag_window(
            "in_tns", now - timedelta(minutes=30), now
        )
    assert exhausted is False
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


async def _ingest_with_pages(monkeypatch, fetch_page):
    service = LsstFinkIngestionService()
    monkeypatch.setattr(
        service, "_get_window_start",
        AsyncMock(return_value=datetime.now(timezone.utc) - timedelta(minutes=10)),
    )
    monkeypatch.setattr(service, "_ensure_source", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_insert_alert", AsyncMock(return_value=1))
    monkeypatch.setattr(service, "_fetch_page", fetch_page(service))
    session = AsyncMock()
    session.add = MagicMock()
    await service.ingest(session)
    return session.add.call_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", [1, 3, 5])
async def test_one_summary_warning_counts_the_failed_tags(failing, monkeypatch, caplog):
    def pages(service):
        async def fetch_page(tag, start, stop, n=PAGE_SIZE):
            if tag in LSST_TAGS[:failing]:
                service._failed_tags.add(tag)
                return None
            return []
        return fetch_page

    with caplog.at_level(logging.WARNING):
        log = await _ingest_with_pages(monkeypatch, pages)

    messages = [r.message for r in _warnings(caplog)]
    assert len(messages) == 1
    assert messages[0].startswith(f"{failing} of 5 tags failed, window kept for retry")
    assert log.status == "partial"
    assert log.cursor_position is None


@pytest.mark.asyncio
async def test_a_tag_that_fails_on_a_later_page_is_counted_as_failed(monkeypatch, caplog):
    mjd_now = 40587 + datetime.now(timezone.utc).timestamp() / 86400
    first_page = [
        {"r:midpointMjdTai": mjd_now - 0.001 - i * 1e-7} for i in range(PAGE_SIZE)
    ]

    def pages(service):
        calls = {"n": 0}

        async def fetch_page(tag, start, stop, n=PAGE_SIZE):
            if tag != LSST_TAGS[0]:
                return []
            calls["n"] += 1
            if calls["n"] == 1:
                return first_page
            service._failed_tags.add(tag)
            return None
        return fetch_page

    with caplog.at_level(logging.WARNING):
        log = await _ingest_with_pages(monkeypatch, pages)

    summary = [r.message for r in caplog.records if "tags failed" in r.message]
    assert len(summary) == 1
    assert summary[0].startswith("1 of 5 tags failed")
    assert log.status == "partial"


@pytest.mark.asyncio
async def test_a_good_lsst_cycle_logs_no_warning_and_the_count_resets(monkeypatch, caplog):
    def pages(service):
        service._failed_tags.add("left over from the previous cycle")

        async def fetch_page(tag, start, stop, n=PAGE_SIZE):
            return []
        return fetch_page

    with caplog.at_level(logging.WARNING):
        log = await _ingest_with_pages(monkeypatch, pages)

    assert _warnings(caplog) == []
    assert log.status == "completed"
    assert log.cursor_position is not None
