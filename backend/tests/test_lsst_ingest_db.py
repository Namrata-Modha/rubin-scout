"""
LSST ingest() end to end on a real Postgres (see conftest.py), with a FAKE Fink.

FakeFink stands in for LsstFinkIngestionService._fetch_page and the clock is
faked too. Nothing here contacts the real Fink API or measures its behaviour: the
arrival delays are made up by each test.
"""

from datetime import datetime, timedelta, timezone

import pytest
from astropy.time import Time
from httpx import ASGITransport, AsyncClient

from app.ingestion import lsst_service
from app.ingestion.lsst_service import LSST_TAGS, LsstFinkIngestionService

T0 = datetime(2026, 12, 26, 4, 0, tzinfo=timezone.utc)


def minutes(n) -> timedelta:
    return timedelta(minutes=n)


class FakeFink:
    """MOCK. Serves an alert once it has "arrived", newest first, as Fink does."""

    def __init__(self):
        self.now = T0
        self.requests = 0
        self.failing = False
        self._alerts = []  # (observed, arrives, tag, alert)

    def add(self, observed, delay=timedelta(0), tag=LSST_TAGS[0]):
        n = len(self._alerts) + 1
        self._alerts.append((observed, observed + delay, tag, {
            "r:diaObjectId": n, "r:diaSourceId": n, "r:ra": 10.0, "r:dec": -10.0,
            "r:midpointMjdTai": Time(observed).mjd,
        }))

    async def fetch_page(self, tag, start, stop, n=500):
        self.requests += 1
        if self.failing:
            return None
        start, stop = (
            datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc)
            for s in (start, stop)
        )
        found = [
            (observed, alert) for observed, arrives, alert_tag, alert in self._alerts
            if alert_tag == tag and start <= observed < stop and arrives <= self.now
        ]
        found.sort(key=lambda pair: pair[0], reverse=True)
        return [alert for _, alert in found[:n]]


@pytest.fixture
def fink(monkeypatch):
    fake = FakeFink()

    class FakeClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake.now

    monkeypatch.setattr(lsst_service, "datetime", FakeClock)
    monkeypatch.setattr(
        LsstFinkIngestionService, "_fetch_page",
        lambda self, tag, start, stop, n=500: fake.fetch_page(tag, start, stop, n),
    )
    return fake


@pytest.fixture
def run(pg, fink):
    """Run one ingestion cycle at a given time."""
    maker = pg.sessionmaker()

    async def _run(at=None):
        if at is not None:
            fink.now = at
        async with maker() as session:
            return await LsstFinkIngestionService().ingest(session)

    return _run


def set_cursor(pg, cursor):
    """A completed run that reached `cursor`, as the old code left it."""
    pg.sql(
        "INSERT INTO ingestion_log (source, status, started_at, completed_at, cursor_position) "
        "VALUES ('fink_lsst', 'completed', %s, %s, %s)", (cursor, cursor, cursor),
    )


def runs(pg):
    """(status, cursor_position) of every run, oldest first."""
    return pg.sql(
        "SELECT status, cursor_position FROM ingestion_log WHERE source = 'fink_lsst' ORDER BY id"
    )


def stored(pg):
    return [r[0] for r in pg.sql("SELECT external_id FROM alerts_live ORDER BY id")]


async def get(pg, monkeypatch, path, method="GET"):
    """Call the real app against this test's database."""
    from app.database import get_db
    from app.main import app
    from app.security import limiter, require_admin_key

    maker = pg.sessionmaker()

    async def _db():
        async with maker() as session:
            yield session

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setitem(app.dependency_overrides, get_db, _db)
    monkeypatch.setitem(app.dependency_overrides, require_admin_key, lambda: True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.request(method, path)


# --------------------------------------------------------------------------- #
# Storage guard                                                                #
# --------------------------------------------------------------------------- #

def limit_mb(monkeypatch, value):
    monkeypatch.setattr(lsst_service.settings, "lsst_storage_limit_mb", value)


async def test_runs_normally_below_the_storage_limit(pg, fink, run):
    set_cursor(pg, T0 - minutes(90))
    await run()
    assert runs(pg)[-1][0] == "completed"
    assert fink.requests == len(LSST_TAGS)


async def test_pauses_at_the_limit_then_resumes_from_the_old_cursor(pg, fink, run, monkeypatch):
    cursor = T0 - minutes(90)
    set_cursor(pg, cursor)
    fink.add(cursor + minutes(1))

    async def exactly_420(self, session):
        return 420.0

    with monkeypatch.context() as patch:
        patch.setattr(LsstFinkIngestionService, "_database_size_mb", exactly_420)
        assert await run() == 0

    assert fink.requests == 0
    assert stored(pg) == []
    assert runs(pg)[-1] == ("paused", None)
    reason, size = pg.sql(
        "SELECT error_message, query_params->>'database_size_mb' FROM ingestion_log "
        "ORDER BY id DESC LIMIT 1"
    )[0]
    assert "420.0 MB, at or above the 420 MB limit" in reason
    assert size == "420.0"

    # Room again an hour later: it carries on from the cursor it had.
    assert await run(T0 + minutes(60)) == 1
    window_start = pg.scalar(
        "SELECT query_params->>'window_start' FROM ingestion_log ORDER BY id DESC LIMIT 1"
    )
    assert datetime.fromisoformat(window_start) == cursor
    assert runs(pg)[-1] == ("completed", cursor + minutes(30))


async def test_the_guard_measures_the_real_database(pg, fink, run, monkeypatch):
    """No stand-in for the size here: a migrated empty database is over 1 MB."""
    limit_mb(monkeypatch, 1)
    await run()
    assert runs(pg)[-1][0] == "paused"
    size = float(pg.scalar("SELECT query_params->>'database_size_mb' FROM ingestion_log"))
    actual = pg.scalar("SELECT pg_database_size(current_database())") / 1024 / 1024
    assert size == pytest.approx(actual, abs=1)


async def test_a_failed_size_check_warns_and_the_run_goes_ahead(
    pg, fink, run, monkeypatch, caplog
):
    set_cursor(pg, T0 - minutes(90))
    fink.add(T0 - minutes(89))
    monkeypatch.setattr(
        lsst_service, "_DATABASE_SIZE_SQL", "SELECT pg_database_size('no_such_database')"
    )
    assert await run() == 1
    assert runs(pg)[-1][0] == "completed"
    assert "Could not read the database size" in caplog.text


async def test_status_route_shows_the_pause_and_not_a_stall(pg, fink, run, monkeypatch):
    # A real stall first, then a pause: the pause is what is happening now.
    for _ in range(3):
        pg.sql("INSERT INTO ingestion_log (source, status, query_params) "
               "VALUES ('fink_lsst', 'partial', '{\"window_start\": \"x\"}')")
    assert (await get(pg, monkeypatch, "/api/ingest/lsst/status")).status_code == 503

    limit_mb(monkeypatch, 1)
    await run()

    response = await get(pg, monkeypatch, "/api/ingest/lsst/status")
    body = response.json()["lsst_ingestion"]
    assert response.status_code == 200
    assert body["paused"] is True and body["stalled"] is False
    assert "at or above the 1 MB limit" in body["pause_reason"]


async def test_a_pause_does_not_hide_a_real_stall(pg, fink):
    """Three identical partial windows, with a pause in the middle, are a stall."""
    for status in ("partial", "paused", "partial", "partial"):
        pg.sql("INSERT INTO ingestion_log (source, status, query_params) "
               "VALUES ('fink_lsst', %s, '{\"window_start\": \"x\"}')", (status,))
    async with pg.sessionmaker()() as session:
        status = await LsstFinkIngestionService().check_stall(session)
    assert status["stalled"] is True and status["paused"] is False


async def test_a_pause_is_not_a_check_and_the_trigger_says_paused(pg, fink, run, monkeypatch):
    set_cursor(pg, T0 - minutes(90))
    await run()
    before = (await get(pg, monkeypatch, "/api/alerts/live/status")).json()["sources"]

    limit_mb(monkeypatch, 1)
    fink.now = T0 + minutes(15)
    response = await get(pg, monkeypatch, "/api/ingest/lsst/trigger", method="POST")

    assert response.status_code == 200
    assert response.json()["status"] == "paused"
    assert "at or above" in response.json()["error"]
    after = (await get(pg, monkeypatch, "/api/alerts/live/status")).json()["sources"]
    assert after[0]["last_checked_at"] == before[0]["last_checked_at"]
