"""
The in-memory record of SIMBAD "no match" answers, and how the scheduler's
batch query uses it.

No network, no database: a fake clock, fake SIMBAD hosts and a fake session.
"""
import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from astropy.table import Table
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

import app.enrichment.crossmatch as xm
import app.ingestion.scheduler as sched
from app.enrichment.crossmatch import EnrichmentService
from app.models.models import Object

CDS = "simbad.cds.unistra.fr"
HARVARD = "simbad.harvard.edu"
HOUR = 3600.0
DAY = 24 * HOUR

MATCH = {"name": "M31", "otype": "Galaxy", "distance_arcsec": 1.0}
DOWN = xm.SimbadUnavailable("down")
UNREADABLE = xm.SimbadUnreadable("KeyError: 'main_id'")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeHosts:
    """Stands in for _query_simbad_host. Each host maps to an exception to
    raise, a match dict, or None for "answered, no match"."""

    def __init__(self):
        self.set_all(None)
        self.calls = []

    def set_all(self, value):
        self.behaviour = {CDS: value, HARVARD: value}

    def __call__(self, host, ra, dec, radius):
        self.calls.append(host)
        value = self.behaviour[host]
        if isinstance(value, BaseException):
            raise value
        return value


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(clock, monkeypatch):
    service = EnrichmentService(clock=clock)
    service._simbad_hosts = lambda: [CDS, HARVARD]
    service.fake = FakeHosts()
    service._query_simbad_host = service.fake
    monkeypatch.setattr(xm, "SIMBAD_RATE_LIMIT_SECONDS", 0)
    return service


def _objs(n):
    return [Object(oid=f"SN{i}", ra=float(i), dec=2.0, classification="SNIa") for i in range(n)]


async def _run(service, objects):
    return await service.enrich_batch(AsyncMock(), objects)


# --- what is recorded -------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "behaviour",
    [{CDS: None, HARVARD: DOWN}, {CDS: DOWN, HARVARD: None}],
    ids=["primary", "mirror"],
)
async def test_an_empty_answer_is_recorded_whichever_host_gives_it(svc, behaviour):
    svc.fake.behaviour = behaviour
    assert await _run(svc, _objs(1)) == 1
    assert svc.recent_no_match_oids() == {"SN0"}
    assert svc.recently_failed_oids() == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "behaviour",
    [
        {CDS: MATCH, HARVARD: MATCH},
        {CDS: DOWN, HARVARD: MATCH},
        {CDS: UNREADABLE, HARVARD: UNREADABLE},
        {CDS: UNREADABLE, HARVARD: DOWN},
        {CDS: DOWN, HARVARD: UNREADABLE},
        {CDS: UNREADABLE, HARVARD: None},
        {CDS: UNREADABLE, HARVARD: MATCH},
        {CDS: DOWN, HARVARD: DOWN},
    ],
    ids=[
        "match", "mirror-match", "unreadable-both", "unreadable-then-down",
        "down-then-unreadable", "unreadable-then-empty", "unreadable-then-match",
        "failed-both",
    ],
)
async def test_nothing_but_a_clean_empty_answer_is_recorded(svc, behaviour):
    svc.fake.behaviour = behaviour
    await _run(svc, _objs(1))
    assert svc.recent_no_match_oids() == set()


@pytest.mark.asyncio
async def test_a_call_cut_off_by_the_per_call_timeout_is_not_recorded(svc, monkeypatch):
    async def never_returns(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(xm.asyncio, "to_thread", never_returns)
    monkeypatch.setattr(xm, "SIMBAD_CALL_TIMEOUT_SECONDS", 0.02)
    await _run(svc, _objs(1))
    assert svc.recent_no_match_oids() == set()
    assert svc.recently_failed_oids() == {"SN0"}


@pytest.mark.asyncio
async def test_an_empty_answer_does_not_leak_onto_the_next_object(svc):
    answers = {0.0: None, 1.0: UNREADABLE}

    def by_object(host, ra, dec, radius):
        value = answers[ra]
        if isinstance(value, BaseException):
            raise value
        return value

    svc._query_simbad_host = by_object
    await _run(svc, _objs(2))
    assert svc.recent_no_match_oids() == {"SN0"}


@pytest.mark.parametrize(
    "result",
    [None, Table(names=("main_id", "ra", "dec", "otype"), dtype=("U10", "f8", "f8", "U8"))],
    ids=["none", "zero-rows"],
)
def test_only_no_result_or_zero_rows_is_an_empty_answer(result):
    client = MagicMock()
    client.query_region.return_value = result
    with patch.object(xm, "_simbad_client", return_value=client):
        assert EnrichmentService()._query_simbad_host(CDS, 10.0, 20.0) is None


@pytest.mark.asyncio
async def test_a_row_outside_the_radius_is_a_match_and_is_not_recorded(svc):
    """The cone is applied by SIMBAD; the client does not re-check the radius."""
    del svc._query_simbad_host
    client = MagicMock()
    client.query_region.return_value = Table(
        rows=[("FAR", 1.0, 2.0 + 30.0 / 3600, "Star")], names=("main_id", "ra", "dec", "otype")
    )
    obj = Object(oid="SN0", ra=1.0, dec=2.0, classification="SNIa")
    session = AsyncMock()
    with patch.object(xm, "_simbad_client", return_value=client):
        assert await svc.enrich_batch(session, [obj]) == 1
    session.execute.assert_awaited_once()
    assert svc.recent_no_match_oids() == set()


@pytest.mark.asyncio
async def test_the_object_lookup_path_records_nothing(svc):
    assert svc._query_simbad(1.0, 2.0) is None
    assert svc.recent_no_match_oids() == set()


@pytest.mark.asyncio
async def test_a_late_match_clears_the_entry(svc):
    await _run(svc, _objs(2))
    assert svc.recent_no_match_oids() == {"SN0", "SN1"}
    svc.fake.set_all(MATCH)
    await _run(svc, _objs(1))
    assert svc.recent_no_match_oids() == {"SN1"}


# --- expiry and cap ---------------------------------------------------------

@pytest.mark.asyncio
async def test_a_no_match_entry_lasts_24_hours(svc, clock):
    assert xm.SIMBAD_NO_MATCH_SKIP_SECONDS == DAY
    await _run(svc, _objs(1))
    clock.now += DAY - 1
    assert svc.recent_no_match_oids() == {"SN0"}
    clock.now += 1
    assert svc.recent_no_match_oids() == set()
    assert not svc._no_match


def test_the_record_never_exceeds_5000_and_drops_the_oldest_first(clock):
    service = EnrichmentService(clock=clock)
    assert xm.SIMBAD_NO_MATCH_MAX_ENTRIES == 5000
    for i in range(5300):
        clock.now += 1
        service._record_no_match(f"o{i}")
        assert len(service._no_match) <= 5000
    assert service.recent_no_match_oids() == {f"o{i}" for i in range(300, 5300)}


def test_the_two_records_are_separate(clock):
    service = EnrichmentService(clock=clock)
    service._record_failure("failed")
    service._record_no_match("empty")
    assert service.recently_failed_oids() == {"failed"}
    assert service.recent_no_match_oids() == {"empty"}
    clock.now += 6 * HOUR
    assert service.recently_failed_oids() == set()
    assert service.recent_no_match_oids() == {"empty"}


# --- the unreadable record --------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "behaviour, recorded",
    [
        ({CDS: UNREADABLE, HARVARD: None}, True),
        ({CDS: UNREADABLE, HARVARD: DOWN}, True),
        ({CDS: UNREADABLE, HARVARD: UNREADABLE}, True),
        ({CDS: DOWN, HARVARD: UNREADABLE}, True),
        ({CDS: UNREADABLE, HARVARD: MATCH}, False),
        ({CDS: MATCH, HARVARD: MATCH}, False),
        ({CDS: DOWN, HARVARD: MATCH}, False),
        ({CDS: None, HARVARD: None}, False),
        ({CDS: DOWN, HARVARD: None}, False),
        ({CDS: DOWN, HARVARD: DOWN}, False),
    ],
    ids=[
        "unreadable-then-empty", "unreadable-then-down", "unreadable-both",
        "down-then-unreadable", "unreadable-then-match", "match", "mirror-match",
        "empty", "down-then-empty", "failed-both",
    ],
)
async def test_what_is_recorded_as_unreadable(svc, behaviour, recorded):
    svc.fake.behaviour = behaviour
    await _run(svc, _objs(1))
    assert svc.recently_unreadable_oids() == ({"SN0"} if recorded else set())


@pytest.mark.asyncio
async def test_a_match_clears_the_unreadable_entry(svc):
    svc.fake.set_all(UNREADABLE)
    await _run(svc, _objs(2))
    assert svc.recently_unreadable_oids() == {"SN0", "SN1"}
    svc.fake.set_all(MATCH)
    await _run(svc, _objs(1))
    assert svc.recently_unreadable_oids() == {"SN1"}


@pytest.mark.asyncio
async def test_enrich_batch_itself_does_not_skip_unreadable_objects(svc):
    svc._record_unreadable("SN0")
    svc.fake.set_all(None)
    assert await _run(svc, _objs(1)) == 1
    assert svc.fake.calls == [CDS]


@pytest.mark.asyncio
async def test_three_adjacent_unreadable_objects_still_trip_the_stop(svc):
    svc.fake.set_all(UNREADABLE)
    await _run(svc, _objs(5))
    assert svc.simbad_paused()
    assert svc.recently_unreadable_oids() == {"SN0", "SN1", "SN2"}
    assert svc.recently_failed_oids() == set()


def test_an_unreadable_entry_lasts_6_hours(clock):
    service = EnrichmentService(clock=clock)
    assert xm.SIMBAD_UNREADABLE_SKIP_SECONDS == 6 * HOUR
    service._record_unreadable("SN0")
    clock.now += 6 * HOUR - 1
    assert service.recently_unreadable_oids() == {"SN0"}
    clock.now += 1
    assert service.recently_unreadable_oids() == set()


def test_the_unreadable_record_never_exceeds_5000_and_drops_the_oldest_first(clock):
    service = EnrichmentService(clock=clock)
    assert xm.SIMBAD_UNREADABLE_MAX_ENTRIES == 5000
    for i in range(5300):
        clock.now += 1
        service._record_unreadable(f"o{i}")
        assert len(service._unreadable) <= 5000
    assert service.recently_unreadable_oids() == {f"o{i}" for i in range(300, 5300)}


# --- the scheduler query ----------------------------------------------------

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


def _literal(statement):
    return str(statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    ))


@pytest.mark.asyncio
async def test_the_query_is_unchanged_when_all_sets_are_empty(cycle):
    _service, session = cycle
    await sched.run_ingestion_cycle()
    expected = (
        select(Object)
        .where(Object.cross_match_catalog.is_(None))
        .where(Object.classification.is_distinct_from("FRB"))
        .order_by(Object.created_at.desc())
        .limit(50)
    )
    assert _literal(session.execute.await_args.args[0]) == _literal(expected)


@pytest.mark.asyncio
async def test_the_query_excludes_the_union_of_all_sets_before_the_limit(cycle):
    service, session = cycle
    service._record_failure("SN_failed")
    service._record_failure("SN_both")
    service._record_no_match("SN_both")
    service._record_no_match("SN_empty")
    service._record_unreadable("SN_both")
    service._record_unreadable("SN_unreadable")
    await sched.run_ingestion_cycle()

    statement = session.execute.await_args.args[0]
    params = statement.compile(dialect=postgresql.dialect()).params
    lists = [v for v in params.values() if isinstance(v, (list, set, tuple))]
    assert [sorted(v) for v in lists] == [["SN_both", "SN_empty", "SN_failed", "SN_unreadable"]]
    sql = _literal(statement)
    assert sql.count("NOT IN") == 1
    assert sql.index("NOT IN") < sql.index("LIMIT 50")


@pytest.mark.asyncio
async def test_three_full_records_stay_well_under_the_bind_parameter_limit(cycle):
    service, session = cycle
    for i in range(5000):
        service._record_failure(f"failed{i}")
        service._record_no_match(f"empty{i}")
        service._record_unreadable(f"unreadable{i}")
    await sched.run_ingestion_cycle()

    compiled = session.execute.await_args.args[0].compile(
        dialect=postgresql.asyncpg.dialect(), compile_kwargs={"render_postcompile": True}
    )
    assert 15_000 <= len(compiled.positiontup) < 15_100
    assert len(compiled.positiontup) < 32_000 / 2


# --- logging ----------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failed, empty, unreadable", [(2, 3, 4), (2, 0, 0), (0, 3, 0), (0, 0, 4)]
)
async def test_the_nothing_to_try_line_counts_each_reason(
    cycle, caplog, failed, empty, unreadable
):
    service, _session = cycle
    for i in range(failed):
        service._record_failure(f"failed{i}")
    for i in range(empty):
        service._record_no_match(f"empty{i}")
    for i in range(unreadable):
        service._record_unreadable(f"unreadable{i}")
    with caplog.at_level(logging.INFO, logger=sched.__name__):
        await sched.run_ingestion_cycle()
    lines = [r for r in caplog.records if "No unenriched objects" in r.message]
    assert [(r.levelno, r.message) for r in lines] == [(
        logging.INFO,
        f"✓ No unenriched objects to try ({failed} skipped as recently failed, "
        f"{empty} skipped as recent no match, {unreadable} skipped as unreadable)",
    )]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.asyncio
async def test_the_warning_counts_only_recently_failed_objects(svc, caplog):
    svc._record_failure("old_failed")
    for i in range(7):
        svc._record_no_match(f"old_empty{i}")
        svc._record_unreadable(f"old_unreadable{i}")
    svc.fake.set_all(xm.SimbadUnavailable(str(requests.ReadTimeout("slow"))))
    with caplog.at_level(logging.WARNING):
        await _run(svc, _objs(10))
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "1 objects skipped as recently failed" in warnings[0].message
    assert "no match" not in warnings[0].message
    assert "unreadable" not in warnings[0].message


# --- end to end over several cycles -----------------------------------------

@pytest.mark.asyncio
async def test_never_matching_objects_are_walked_through_and_revisited_after_24_hours(
    cycle, clock, monkeypatch
):
    service, session = cycle
    monkeypatch.setattr(xm, "SIMBAD_RATE_LIMIT_SECONDS", 0)
    service._simbad_hosts = lambda: [CDS, HARVARD]
    asked = []

    def never_matches(host, ra, dec, radius):
        asked.append(int(ra))
        return None

    service._query_simbad_host = never_matches
    newest_first = _objs(120)

    async def execute(statement):
        # Apply the statement's own NOT IN and LIMIT to the fake table.
        params = statement.compile(dialect=postgresql.dialect()).params
        excluded = next((set(v) for v in params.values() if isinstance(v, (list, set))), set())
        rows = [o for o in newest_first if o.oid not in excluded][:statement._limit]
        result = MagicMock()
        result.scalars.return_value.all.return_value = rows
        return result

    session.execute.side_effect = execute

    async def visited_at(seconds):
        clock.now = 1000.0 + seconds
        asked.clear()
        await sched.run_ingestion_cycle()
        return list(asked)

    quarter = 15 * 60
    assert await visited_at(0) == list(range(0, 50))
    assert await visited_at(quarter) == list(range(50, 100))
    assert await visited_at(2 * quarter) == list(range(100, 120))
    assert await visited_at(3 * quarter) == []
    assert await visited_at(DAY - 1) == []
    assert await visited_at(DAY) == list(range(0, 50))


@pytest.mark.asyncio
async def test_scattered_unreadable_objects_do_not_stall_the_step(cycle, clock, monkeypatch):
    service, session = cycle
    monkeypatch.setattr(xm, "SIMBAD_RATE_LIMIT_SECONDS", 0)
    service._simbad_hosts = lambda: [CDS, HARVARD]
    unreadable = {0, 10, 20}
    asked = []

    def query(host, ra, dec, radius):
        # One entry per object: a retry on the mirror is the same visit.
        if int(ra) not in asked:
            asked.append(int(ra))
        if int(ra) in unreadable:
            raise UNREADABLE
        return None

    service._query_simbad_host = query
    newest_first = _objs(500)

    async def execute(statement):
        params = statement.compile(dialect=postgresql.dialect()).params
        excluded = next((set(v) for v in params.values() if isinstance(v, (list, set))), set())
        rows = [o for o in newest_first if o.oid not in excluded][:statement._limit]
        result = MagicMock()
        result.scalars.return_value.all.return_value = rows
        return result

    session.execute.side_effect = execute

    async def visited_at(seconds):
        clock.now = 1000.0 + seconds
        asked.clear()
        await sched.run_ingestion_cycle()
        return list(asked)

    quarter = 15 * 60
    for n in range(5):
        assert await visited_at(n * quarter) == list(range(50 * n, 50 * n + 50))
        assert not service.simbad_paused()
        assert service.recently_unreadable_oids() == {"SN0", "SN10", "SN20"}

    # Still left out one second before the 6 hours are up.
    assert await visited_at(6 * HOUR - 1) == list(range(250, 300))
    assert not service.simbad_paused()

    # They expire together and, with their neighbours still skipped, are now
    # adjacent at the front: all three are asked again and trip the stop once.
    assert await visited_at(6 * HOUR) == [0, 10, 20]
    assert service.simbad_paused()
    assert service.recently_unreadable_oids() == {"SN0", "SN10", "SN20"}

    # After the pause they are skipped again and the walk continues.
    assert await visited_at(7 * HOUR) == list(range(300, 350))
    assert not service.simbad_paused()
