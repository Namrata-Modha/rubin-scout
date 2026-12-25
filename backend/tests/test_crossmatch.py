"""
Unit tests for SIMBAD enrichment: the lookup itself, its limits and host fallback.

No database, and no network beyond 127.0.0.1: SIMBAD's HTTP answers and the
rate-limit sleep are faked, and Object instances are constructed in memory.
"""
from unittest.mock import AsyncMock, patch

import pytest

from app.enrichment.crossmatch import SIMBAD_RATE_LIMIT_SECONDS, EnrichmentService
from app.models.models import Object

# ---------------------------------------------------------------------------
# enrich_batch applies a real (non-blocking) rate-limit delay
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_enrich_batch_rate_limits_with_sleep():
    svc = EnrichmentService()
    svc.enrich_object = AsyncMock()
    session = AsyncMock()
    obj = Object(oid="SN1", ra=1.0, dec=2.0, classification="SNIa")

    with patch(
        "app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()
    ) as sleep:
        await svc.enrich_batch(session, [obj])

    sleep.assert_awaited_with(SIMBAD_RATE_LIMIT_SECONDS)


# ---------------------------------------------------------------------------
# FRBs are excluded from the 5-arcsec SIMBAD path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_enrich_batch_skips_frb_objects():
    svc = EnrichmentService()
    svc.enrich_object = AsyncMock()
    session = AsyncMock()

    frb = Object(oid="FRB20180725A", ra=1.0, dec=2.0, classification="FRB")
    sn = Object(oid="SN1", ra=3.0, dec=4.0, classification="SNIa")

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        enriched = await svc.enrich_batch(session, [frb, sn])

    # Only the supernova was enriched; the FRB was skipped entirely.
    assert enriched == 1
    svc.enrich_object.assert_awaited_once()
    assert svc.enrich_object.await_args.args[1] == "SN1"


# ---------------------------------------------------------------------------
# Bounded SIMBAD step: per-call timeout, step budget, short transactions
# ---------------------------------------------------------------------------

import asyncio  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import app.enrichment.crossmatch as xm  # noqa: E402


async def _never_returns(*_args, **_kwargs):
    await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_a_hung_simbad_call_is_cut_off_at_the_per_call_timeout():
    svc = EnrichmentService()
    session = AsyncMock()

    svc._query_simbad_host = _never_returns
    with patch.object(xm, "SIMBAD_CALL_TIMEOUT_SECONDS", 0.05):
        answered = await asyncio.wait_for(svc.enrich_object(session, "oid1", 1.0, 2.0), 5)

    assert answered is False
    session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_per_call_timeout_constant_is_about_fifteen_seconds():
    assert 5 <= xm.SIMBAD_CALL_TIMEOUT_SECONDS <= 30
    assert 120 <= xm.SIMBAD_STEP_BUDGET_SECONDS <= 600


@pytest.mark.asyncio
async def test_batch_ends_cleanly_when_the_step_budget_is_spent():
    svc = EnrichmentService()
    svc.enrich_object = AsyncMock(return_value=True)
    session = AsyncMock()
    objs = [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(10)]

    # Clock: start at 0 (deadline = budget); the loop reads it once per object.
    # Objects 0-2 run inside the budget, the 4th read is past it.
    ticks = iter([0.0, 1.0, 2.0, 3.0, xm.SIMBAD_STEP_BUDGET_SECONDS + 1])
    with patch("app.enrichment.crossmatch.time.monotonic", side_effect=lambda: next(ticks)), patch(
        "app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()
    ):
        enriched = await svc.enrich_batch(session, objs)

    assert enriched == 3
    assert svc.enrich_object.await_count == 3


@pytest.mark.asyncio
async def test_batch_stops_after_consecutive_timeouts_instead_of_leaking_threads():
    svc = EnrichmentService()
    svc._simbad_hosts = lambda: ["simbad.cds.unistra.fr"]   # single host: no fallback
    svc.enrich_object = AsyncMock(return_value=False)
    session = AsyncMock()
    objs = [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(20)]

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        enriched = await svc.enrich_batch(session, objs)

    assert enriched == 0
    assert svc.enrich_object.await_count == xm.SIMBAD_MAX_CONSECUTIVE_TIMEOUTS


@pytest.mark.asyncio
async def test_a_successful_answer_resets_the_consecutive_timeout_count():
    svc = EnrichmentService()
    svc._simbad_hosts = lambda: ["simbad.cds.unistra.fr"]   # single host: no fallback
    # timeout, timeout, ok, timeout, timeout, ok ... never 3 in a row.
    svc.enrich_object = AsyncMock(side_effect=[False, False, True] * 4)
    session = AsyncMock()
    objs = [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(12)]

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        enriched = await svc.enrich_batch(session, objs)

    assert enriched == 4
    assert svc.enrich_object.await_count == 12


@pytest.mark.asyncio
async def test_no_transaction_is_open_while_waiting_on_simbad():
    """The caller's read transaction is ended before the first SIMBAD call,
    and each match is committed before the next call starts."""
    svc = EnrichmentService()
    events: list[str] = []
    session = AsyncMock()
    session.commit = AsyncMock(side_effect=lambda: events.append("commit"))
    session.execute = AsyncMock()

    async def fake_query(host, ra, dec, radius):
        events.append("simbad")
        return {"name": "X", "otype": "Star", "distance_arcsec": 1.0}

    svc._query_simbad_host = fake_query
    objs = [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(2)]

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        await svc.enrich_batch(session, objs)

    assert events == ["commit", "simbad", "commit", "simbad", "commit"]


@pytest.mark.asyncio
async def test_objects_are_snapshotted_so_commit_cannot_break_attribute_access():
    """expire_on_commit is False in prod, but the batch must not depend on it:
    values are read before the first commit."""
    svc = EnrichmentService()
    svc.enrich_object = AsyncMock(return_value=True)
    session = AsyncMock()
    obj = MagicMock(oid="SN1", ra=1.0, dec=2.0, classification="SNIa", cross_match_catalog=None)

    def expire(*_a, **_k):
        obj.oid = obj.ra = obj.dec = None  # simulate expired attributes

    session.commit = AsyncMock(side_effect=expire)
    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        await svc.enrich_batch(session, [obj])

    assert svc.enrich_object.await_args.args[1:] == ("SN1", 1.0, 2.0)


# ---------------------------------------------------------------------------
# Host fallback: CDS -> Harvard mirror, real socket timeouts, honest failures
# ---------------------------------------------------------------------------

import logging  # noqa: E402

import httpx  # noqa: E402

CDS = "simbad.cds.unistra.fr"
HARVARD = "simbad.harvard.edu"


def _objs(n):
    return [Object(oid=f"SN{i}", ra=1.0, dec=2.0, classification="SNIa") for i in range(n)]


def _by_host(down: set):
    """enrich_object stand-in: hosts in `down` fail, the others answer."""
    calls = []

    async def fake(session, oid, ra, dec, host=None):
        calls.append(host)
        return host not in down

    return AsyncMock(side_effect=fake), calls


@pytest.mark.asyncio
async def test_default_host_is_cds_then_the_mirror():
    assert EnrichmentService()._simbad_hosts() == [CDS, HARVARD]


@pytest.mark.asyncio
async def test_simbad_server_setting_picks_the_primary_and_the_other_is_the_fallback():
    svc = EnrichmentService()
    with patch("app.enrichment.crossmatch.get_settings") as gs:
        gs.return_value.simbad_server = HARVARD
        assert svc._simbad_hosts() == [HARVARD, CDS]


@pytest.mark.asyncio
async def test_an_unknown_simbad_server_falls_back_to_the_default_with_a_warning(caplog):
    svc = EnrichmentService()
    with patch("app.enrichment.crossmatch.get_settings") as gs, caplog.at_level(logging.WARNING):
        gs.return_value.simbad_server = "simbad.example.org"
        assert svc._simbad_hosts() == [CDS, HARVARD]
    assert "simbad.example.org" in caplog.text


@pytest.mark.asyncio
async def test_first_failure_switches_the_rest_of_the_cycle_to_the_mirror(caplog):
    svc = EnrichmentService()
    svc.enrich_object, calls = _by_host(down={CDS})
    session = AsyncMock()

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()), caplog.at_level(logging.INFO):
        enriched = await svc.enrich_batch(session, _objs(4))

    # The failing object is retried on the mirror; later objects skip CDS entirely.
    assert calls == [CDS, HARVARD, HARVARD, HARVARD, HARVARD]
    assert enriched == 4
    # Exactly one summary line per cycle, naming the host that answered.
    summary = [r.message for r in caplog.records if r.message.startswith("Enriched ")]
    assert summary == [f"Enriched 4/4 objects with SIMBAD data; SIMBAD answered by {HARVARD}"]


@pytest.mark.asyncio
async def test_a_healthy_primary_never_touches_the_mirror(caplog):
    svc = EnrichmentService()
    svc.enrich_object, calls = _by_host(down=set())

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()), caplog.at_level(logging.INFO):
        await svc.enrich_batch(AsyncMock(), _objs(3))

    assert set(calls) == {CDS}
    assert f"SIMBAD answered by {CDS}" in caplog.text


@pytest.mark.asyncio
async def test_both_hosts_failing_still_ends_the_step_after_three_failures(caplog):
    svc = EnrichmentService()
    svc.enrich_object, calls = _by_host(down={CDS, HARVARD})

    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()), caplog.at_level(logging.INFO):
        enriched = await svc.enrich_batch(AsyncMock(), _objs(20))

    assert enriched == 0
    # Object 1 tries CDS then the mirror; objects 2 and 3 try the mirror only.
    assert calls == [CDS, HARVARD, HARVARD, HARVARD]
    assert f"no host answered ({CDS}, {HARVARD})" in caplog.text


@pytest.mark.asyncio
async def test_the_mirror_failing_after_the_switch_counts_toward_the_stop():
    """CDS fails once, the mirror answers once, then the mirror dies: the
    consecutive count restarts at the answer and still reaches the cap."""
    svc = EnrichmentService()
    answers = iter([False, True])   # CDS fails, mirror answers object 1
    calls = []

    async def fake(session, oid, ra, dec, host=None):
        calls.append(host)
        return next(answers, False)

    svc.enrich_object = AsyncMock(side_effect=fake)
    with patch("app.enrichment.crossmatch.asyncio.sleep", new=AsyncMock()):
        enriched = await svc.enrich_batch(AsyncMock(), _objs(20))

    assert enriched == 1
    assert calls == [CDS, HARVARD] + [HARVARD] * xm.SIMBAD_MAX_CONSECUTIVE_TIMEOUTS


# --- the lookup: one request, and the type comes with it ---------------------

BETELGEUSE = ("* alf Ori", 88.79293899, 7.407064, "s*r")


def _answer(*rows, columns=("main_id", "ra", "dec", "otype", "dist")):
    """SIMBAD's JSON answer. A row may leave out dist, which is not used."""
    return {
        "metadata": [{"name": c} for c in columns],
        "data": [list(row) + [0.0] * (len(columns) - len(row)) for row in rows],
    }


@pytest.fixture
def simbad_http(monkeypatch):
    """Fake SIMBAD at the HTTP level. set(outcome): JSON to return, a status
    code, a text body or an exception to raise. calls lists the requests."""
    fake = MagicMock(outcome=_answer(), calls=[])

    async def get(self, url, params=None, **_kwargs):
        fake.calls.append((url, params))
        outcome = fake.outcome
        if isinstance(outcome, BaseException):
            raise outcome
        request = httpx.Request("GET", url)
        if isinstance(outcome, int):
            return httpx.Response(outcome, text="busy", request=request)
        if isinstance(outcome, str):
            return httpx.Response(200, text=outcome, request=request)
        return httpx.Response(200, json=outcome, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return fake


@pytest.mark.asyncio
async def test_a_lookup_is_one_request_that_includes_the_type(simbad_http):
    simbad_http.outcome = _answer(BETELGEUSE)
    match = await EnrichmentService()._query_simbad_host(CDS, 88.7929, 7.40706, 10.0)

    assert (match["name"], match["otype"]) == ("* alf Ori", "s*r")
    [(url, params)] = simbad_http.calls
    assert url == f"https://{CDS}/simbad/sim-tap/sync"
    assert "otype" in params["QUERY"]
    assert "CIRCLE('ICRS', 88.79290000, 7.40706000, 0.00277778)" in params["QUERY"]
    assert params["QUERY"].endswith("ORDER BY dist")  # so TOP 1 is the nearest


@pytest.mark.asyncio
@pytest.mark.parametrize("otype", [None, ""], ids=["null", "empty"])
async def test_a_match_without_a_type_has_type_none(simbad_http, otype):
    simbad_http.outcome = _answer(("X", 1.0, 2.0, otype))
    match = await EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0)
    assert match["name"] == "X"
    assert match["otype"] is None


@pytest.mark.asyncio
async def test_a_missing_type_is_stored_as_null(simbad_http):
    simbad_http.outcome = _answer(("X", 1.0, 2.0, None))
    session = AsyncMock()
    assert await EnrichmentService().enrich_object(session, "SN1", 1.0, 2.0) is True
    values = session.execute.await_args.args[0].compile().params
    assert values["cross_match_name"] == "X"
    assert values["cross_match_type"] is None


def test_old_rows_with_the_made_up_type_are_served_as_null():
    assert Object(oid="SN1", cross_match_type="unknown").to_dict()["cross_match_type"] is None
    assert Object(oid="SN1", cross_match_type="QSO").to_dict()["cross_match_type"] == "QSO"


def test_notifications_accept_a_match_without_a_type():
    from app.notifications.service import NotificationService

    untyped = Object(oid="SN1", cross_match_name="X", cross_match_type=None)
    variable = Object(oid="SN2", cross_match_name="Y", cross_match_type="V*")
    kept = NotificationService()._filter_objects(
        [untyped, variable], {"exclude_known_variables": True}
    )
    assert kept == [untyped]


# --- failures are reported as failures, not as "no match" -------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        httpx.ConnectTimeout("connect timed out"),
        httpx.ConnectError("refused"),
        OSError("network is unreachable"),
        404,
        503,
        "<html>down for maintenance</html>",
        {"unexpected": "shape"},
        ValueError("a bug"),
    ],
    ids=["timeout", "refused", "os", "404", "503", "html", "shape", "bug"],
)
async def test_failures_raise_simbad_unavailable_instead_of_returning_none(simbad_http, outcome):
    simbad_http.outcome = outcome
    with pytest.raises(xm.SimbadUnavailable) as info:
        await EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0)
    assert type(info.value) is xm.SimbadUnavailable


@pytest.mark.asyncio
async def test_only_an_answer_with_no_rows_is_no_match(simbad_http):
    simbad_http.outcome = _answer()
    assert await EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        _answer((None, 1.0, 2.0, "Star")),
        _answer(("X", "bad", 2.0, "Star")),
        _answer((1.0, 2.0), columns=("ra", "dec")),
    ],
    ids=["no-name", "bad-position", "missing-columns"],
)
async def test_a_row_that_cannot_be_used_is_unreadable(simbad_http, answer):
    simbad_http.outcome = answer
    with pytest.raises(xm.SimbadUnreadable):
        await EnrichmentService()._query_simbad_host(CDS, 1.0, 2.0)


@pytest.mark.asyncio
async def test_enrich_object_reports_an_unavailable_host_as_a_failed_call():
    svc = EnrichmentService()
    svc._query_simbad_host = AsyncMock(side_effect=xm.SimbadUnavailable("down"))
    session = AsyncMock()
    assert await svc.enrich_object(session, "SN1", 1.0, 2.0, host=CDS) is False
    session.execute.assert_not_called()


# --- the planner's lookup across hosts --------------------------------------

@pytest.mark.asyncio
async def test_the_planner_lookup_falls_through_and_names_the_host_that_answered():
    svc = EnrichmentService()
    hit = {"name": "M31", "otype": "Galaxy", "distance_arcsec": 1.0}

    async def fake(host, ra, dec, radius):
        if host == CDS:
            raise xm.SimbadUnavailable("down")
        return hit

    svc._query_simbad_host = fake
    assert await svc._query_simbad(1.0, 2.0) == (hit, HARVARD)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first, host", [(None, CDS), (xm.SimbadUnavailable("down"), HARVARD)], ids=["primary", "mirror"]
)
async def test_no_match_also_names_the_host(first, host):
    svc = EnrichmentService()
    svc._query_simbad_host = AsyncMock(side_effect=[first, None])
    assert await svc._query_simbad(1.0, 2.0) == (None, host)


@pytest.mark.asyncio
async def test_the_planner_lookup_raises_when_every_host_is_down():
    svc = EnrichmentService()
    svc._query_simbad_host = AsyncMock(side_effect=xm.SimbadUnavailable("down"))
    with pytest.raises(xm.SimbadUnavailable):
        await svc._query_simbad(1.0, 2.0)
    assert svc._query_simbad_host.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [None, xm.SimbadUnavailable("down")], ids=["empty", "down"])
async def test_unreadable_rows_are_not_reported_as_no_match(second):
    """The first host had rows, so an empty mirror does not settle it."""
    svc = EnrichmentService()
    svc._query_simbad_host = AsyncMock(side_effect=[xm.SimbadUnreadable("bad rows"), second])
    with pytest.raises(xm.SimbadUnreadable):
        await svc._query_simbad(1.0, 2.0)


# --- hosts that accept a connection and never answer --------------------------

@pytest.fixture
async def silent_hosts(monkeypatch):
    """Two local servers that accept, read and never answer. .closed collects
    the hosts whose connection the client has closed."""
    servers, closed = [], []

    async def swallow(reader, writer):
        host = "%s:%d" % writer.get_extra_info("sockname")
        try:
            while await reader.read(1024):
                pass
        except ConnectionError:
            pass
        closed.append(host)
        writer.close()

    for _ in range(2):
        servers.append(await asyncio.start_server(swallow, "127.0.0.1", 0))
    hosts = ["%s:%d" % s.sockets[0].getsockname() for s in servers]
    monkeypatch.setattr(xm, "SIMBAD_TAP_URL", "http://{host}/sync")
    monkeypatch.setattr(EnrichmentService, "_simbad_hosts", lambda self: hosts)
    yield MagicMock(hosts=hosts, closed=closed)
    for server in servers:
        server.close()


@pytest.mark.asyncio
async def test_two_silent_hosts_end_within_the_budget_and_leave_nothing_running(
    silent_hosts, monkeypatch
):
    monkeypatch.setattr(xm, "SIMBAD_LOOKUP_BUDGET_SECONDS", 0.6)
    threads = set(threading.enumerate())
    start = time.monotonic()
    with pytest.raises(xm.SimbadUnavailable):
        await EnrichmentService()._query_simbad(1.0, 2.0)
    assert 0.5 < time.monotonic() - start < 2.0

    await asyncio.sleep(0.1)  # let the servers notice
    assert silent_hosts.closed == silent_hosts.hosts  # both asked, both hung up on
    # asyncio_ is the loop's own idle pool, where host names are resolved.
    assert not [
        t for t in set(threading.enumerate()) - threads if not t.name.startswith("asyncio_")
    ]


@pytest.mark.asyncio
async def test_a_silent_host_cannot_outlast_the_batch_call_limit(silent_hosts, monkeypatch):
    monkeypatch.setattr(xm, "SIMBAD_CALL_TIMEOUT_SECONDS", 0.2)
    svc = EnrichmentService()
    assert await svc.enrich_object(AsyncMock(), "SN1", 1.0, 2.0) is False
    assert [f.error for f in svc._lookup_failures] == ["CallTimeout"]


def test_the_real_limits_add_up():
    assert xm.SIMBAD_LOOKUP_BUDGET_SECONDS < 20
    assert (
        xm.SIMBAD_CONNECT_TIMEOUT_SECONDS + xm.SIMBAD_READ_TIMEOUT_SECONDS
        <= xm.SIMBAD_CALL_TIMEOUT_SECONDS
    )


# --- the separation is real ---------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ra, dec, asked_dec, expected",
    [
        (10.0, 20.0 + 2.5 / 3600, 20.0, 2.5),
        (10.0 + 2.0 / 3600, 60.0, 60.0, 1.0),  # RA is scaled by cos(dec)
    ],
    ids=["dec-offset", "ra-offset"],
)
async def test_the_separation_is_computed_from_the_position(
    simbad_http, ra, dec, asked_dec, expected
):
    simbad_http.outcome = _answer(("OFF", ra, dec, "G"))
    out = await EnrichmentService()._query_simbad_host(CDS, 10.0, asked_dec)
    assert out["distance_arcsec"] == pytest.approx(expected, abs=1e-2)


@pytest.mark.asyncio
async def test_a_match_without_a_position_has_an_unknown_separation_not_zero(simbad_http):
    simbad_http.outcome = _answer(("A", None, None, "Star"))
    out = await EnrichmentService()._query_simbad_host(CDS, 10.0, 20.0)
    assert out["name"] == "A"
    assert out["distance_arcsec"] is None
