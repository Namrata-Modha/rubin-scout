"""
The scheduled TNS step on a real Postgres (see conftest.py), with a FAKE TNS.

Every cycle goes through run_ingestion_cycle, with ALeRCE and SIMBAD stubbed.
FakeTNS and the clock are mocks: nothing here contacts TNS, and nothing here
shows whether TNS really publishes missing files later.
"""

import io
import logging
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.ingestion import scheduler as sched
from app.ingestion import tns_service as tns
from app.ingestion.tns_service import TNSIngestionService

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
HEADER = '"objid","name_prefix","name","ra","declination","redshift","type","discoverydate"'


def day(days_ago, now=NOW):
    return (now - timedelta(days=days_ago)).strftime("%Y%m%d")


def row(name="2026abc", type_="", redshift="", prefix="SN"):
    return f'"1","{prefix}","{name}","10.5","-20.5","{redshift}","{type_}","2026-12-20 01:02:03"'


def csv_zip(*rows, header=HEADER, filename="tns.csv"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr(filename, "\n".join(['"2026-12-28 00:00:00 - 23:59:59"', header, *rows]))
    return buffer.getvalue()


class FakeTNS:
    """MOCK. Serves the files it is given; any other date is a 404."""

    def __init__(self):
        self.now = NOW
        self.files = {}
        self.status = None  # answer every request with this HTTP status
        self.asked = []

    def handle(self, request):
        date = request.url.path.rsplit("_", 1)[1].split(".")[0]
        self.asked.append(date)
        if self.status:
            return httpx.Response(self.status)
        if date not in self.files:
            return httpx.Response(404)
        return httpx.Response(200, content=self.files[date])

    def take_asked(self):
        asked, self.asked = self.asked, []
        return asked


@pytest.fixture
def fake(pg, monkeypatch):
    fake = FakeTNS()

    class FakeClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(fake.now.timestamp(), tz)

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(fake.handle), **kwargs)

    monkeypatch.setattr(tns, "datetime", FakeClock)
    monkeypatch.setattr(tns, "httpx", SimpleNamespace(AsyncClient=client))
    monkeypatch.setattr(
        TNSIngestionService, "_get_headers", lambda self: {"User-Agent": "test"}
    )
    monkeypatch.setattr(sched, "async_session", pg.sessionmaker())
    monkeypatch.setattr(sched, "tns_service", TNSIngestionService())
    monkeypatch.setattr(sched.alerce_service, "ingest_recent", AsyncMock(return_value=0))
    monkeypatch.setattr(sched.enrichment_service, "enrich_batch", AsyncMock(return_value=0))
    return fake


@pytest.fixture
def cycle(fake):
    async def _cycle(at=None):
        """Run one shared cycle; return the file dates it asked TNS for."""
        if at is not None:
            fake.now = at
        fake.take_asked()
        await sched.run_ingestion_cycle()
        return fake.take_asked()

    return _cycle


def log(pg, date, status, started_at):
    pg.sql(
        "INSERT INTO ingestion_log (source, status, query_params, started_at) "
        "VALUES ('tns_csv', %s, jsonb_build_object('date', %s::text), %s)",
        (status, date, started_at),
    )


def complete(pg, *days_ago):
    for n in days_ago:
        log(pg, day(n), "completed", NOW - timedelta(days=n - 1))


def statuses(pg, date):
    rows = pg.sql(
        "SELECT status FROM ingestion_log WHERE source = 'tns_csv' "
        "AND query_params->>'date' = %s ORDER BY id", (date,),
    )
    return [r[0] for r in rows]


def add_object(pg, oid="SN2026abc", **values):
    values = {"oid": oid, "ra": 1, "dec": 1, "broker_source": "tns", **values}
    pg.sql(
        f"INSERT INTO objects ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))})",
        tuple(values.values()),
    )


def stored(pg, oid="SN2026abc"):
    return pg.sql(
        "SELECT classification, classification_probability, sub_classification, "
        "classifier_name, host_galaxy_redshift FROM objects WHERE oid = %s", (oid,),
    )[0]


# --- which files are asked for ---------------------------------------------- #

async def test_a_completed_file_is_not_downloaded_again(pg, fake, cycle):
    complete(pg, 2, 3, 4, 5, 6, 7)
    fake.files[day(1)] = csv_zip(row())

    assert await cycle() == [day(1)]
    assert await cycle(NOW + timedelta(minutes=15)) == []
    assert statuses(pg, day(1)) == ["completed"]


async def test_yesterday_is_asked_for_every_cycle_until_it_exists(pg, fake, cycle):
    complete(pg, 2, 3, 4, 5, 6, 7)
    assert await cycle() == [day(1)]
    assert await cycle(NOW + timedelta(minutes=15)) == [day(1)]
    fake.files[day(1)] = csv_zip(row())
    assert await cycle(NOW + timedelta(minutes=30)) == [day(1)]
    assert await cycle(NOW + timedelta(minutes=45)) == []


async def test_a_missing_date_is_found_when_its_file_appears_later(pg, fake, cycle):
    complete(pg, 1, 2, 4, 5, 6, 7)
    log(pg, day(3), "no_data", NOW - timedelta(days=2))
    fake.files[day(3)] = csv_zip(row())

    assert await cycle() == [day(3)]
    assert statuses(pg, day(3)) == ["no_data", "completed"]
    assert stored(pg)[0] is None
    assert await cycle(NOW + timedelta(hours=7)) == []


async def test_at_most_one_older_date_per_cycle(pg, fake, cycle):
    complete(pg, 1)
    asked = [await cycle(NOW + timedelta(minutes=15 * i)) for i in range(7)]
    assert asked == [[day(7)], [day(6)], [day(5)], [day(4)], [day(3)], [day(2)], []]


async def test_six_hours_between_tries_even_across_a_restart(pg, fake, cycle, monkeypatch):
    complete(pg, 1, 2, 4, 5, 6, 7)
    assert await cycle() == [day(3)]

    # A restart: a new service object that remembers nothing.
    monkeypatch.setattr(sched, "tns_service", TNSIngestionService())
    monkeypatch.setattr(sched, "async_session", pg.sessionmaker())
    assert await cycle(NOW + timedelta(minutes=1)) == []
    assert await cycle(NOW + timedelta(hours=5, minutes=59)) == []
    assert await cycle(NOW + timedelta(hours=6)) == [day(3)]


async def test_an_attempt_that_died_halfway_still_counts(pg, fake, cycle):
    """A row left "running" by a crash must not allow an immediate retry."""
    complete(pg, 1, 2, 4, 5, 6, 7)
    log(pg, day(3), "running", NOW - timedelta(minutes=5))
    assert await cycle() == []


async def test_a_date_leaving_the_window_is_reported_once(pg, fake, cycle, caplog):
    complete(pg, 1, 2, 3, 4, 5, 6, 7)
    log(pg, day(8), "no_data", NOW - timedelta(days=7))
    fake.files[day(8)] = csv_zip(row())  # too late: no longer asked for

    with caplog.at_level(logging.WARNING, logger=tns.__name__):
        assert await cycle() == []
        assert await cycle(NOW + timedelta(minutes=15)) == []
        assert await cycle(NOW + timedelta(hours=7)) == []

    warnings = [r.getMessage() for r in caplog.records if r.name == tns.__name__]
    assert len(warnings) == 1
    assert "2026-12-21" in warnings[0]
    assert statuses(pg, day(8)) == ["no_data", "gave_up"]


async def test_a_new_database_reports_nothing(pg, fake, cycle, caplog):
    with caplog.at_level(logging.WARNING, logger=tns.__name__):
        await cycle()
    assert pg.scalar("SELECT count(*) FROM ingestion_log WHERE status = 'gave_up'") == 0


@pytest.mark.parametrize("status", [403, 503])
async def test_no_second_request_when_tns_is_not_answering(pg, fake, cycle, status):
    """Keeps an outage from making the shared cycle wait twice."""
    fake.status = status
    assert await cycle() == [day(1)]
    sched.alerce_service.ingest_recent.assert_awaited_once()


async def test_a_database_error_is_recorded_and_the_cycle_goes_on(pg, fake, cycle):
    """It used to raise out of the TNS step, skip ALeRCE and SIMBAD, and log no row."""
    complete(pg, 2, 3, 4, 5, 6, 7)
    fake.files[day(1)] = csv_zip(row(name="2026ok"), row(name="2026\x00bad"))
    await cycle()
    assert statuses(pg, day(1)) == ["failed"]
    assert pg.scalar("SELECT count(*) FROM objects") == 0
    sched.alerce_service.ingest_recent.assert_awaited_once()


async def test_the_seed_route_downloads_completed_dates_too(pg, fake):
    complete(pg, 1, 2, 3)
    fake.files[day(1)] = csv_zip(row(type_="SN Ia"))
    fake.files[day(2)] = csv_zip(row(type_="SN II"), row(name="2026old"))
    async with pg.sessionmaker()() as session:
        assert await TNSIngestionService().seed_recent_days(session, days=3) == 3

    assert fake.asked == [day(1), day(2), day(3)]
    assert stored(pg)[0] == "SNIa"  # the older file came second and did not win
    assert stored(pg, "SN2026old")[0] is None


# --- what a file may change --------------------------------------------------- #

async def test_a_late_file_does_not_replace_newer_values(pg, fake, cycle):
    complete(pg, 1, 2, 4, 5, 6, 7)
    newer = ("SNIa", 1.0, "SN Ia", "spectroscopic", 0.05)
    add_object(
        pg, classification="SNIa", classification_probability=1.0, sub_classification="SN Ia",
        classifier_name="spectroscopic", host_galaxy_redshift=0.05,
    )
    before = pg.scalar("SELECT updated_at FROM objects")
    fake.files[day(3)] = csv_zip(row(type_="SN II", redshift="0.9"))

    assert await cycle() == [day(3)]
    assert statuses(pg, day(3)) == ["completed"]
    assert stored(pg) == newer
    assert pg.scalar("SELECT updated_at FROM objects") == before


async def test_a_late_file_fills_empty_fields_and_adds_missing_objects(pg, fake, cycle):
    complete(pg, 1, 2, 4, 5, 6, 7)
    add_object(pg, classification_probability=0.5)
    add_object(pg, oid="SN2026typed", sub_classification="Other", classification_probability=0.5)
    fake.files[day(3)] = csv_zip(
        row(type_="SN II", redshift="0.9"),
        row(name="2026typed", type_="SN Ia", redshift="0.2"),
        row(name="2026new", type_="SN Ia"),
    )
    await cycle()
    assert stored(pg) == ("SNII", 1.0, "SN II", "spectroscopic", 0.9)
    # It already has a TNS type, one outside our list: only the redshift was empty.
    assert stored(pg, "SN2026typed") == (None, 0.5, "Other", None, 0.2)
    assert stored(pg, "SN2026new") == ("SNIa", 1.0, "SN Ia", "spectroscopic", None)


async def test_yesterdays_file_still_replaces_values(pg, fake, cycle):
    add_object(
        pg, classification="SNIa", classification_probability=1.0, sub_classification="SN Ia",
        classifier_name="spectroscopic", host_galaxy_redshift=0.05,
    )
    fake.files[day(1)] = csv_zip(row(type_="SN II", redshift="0.06"))
    await cycle()
    assert stored(pg) == ("SNII", 1.0, "SN II", "spectroscopic", 0.06)


async def test_a_blank_type_keeps_the_classification_and_its_confidence(pg, fake, cycle):
    typed = ("SNIa", 1.0, "SN Ia", "spectroscopic", 0.05)
    add_object(
        pg, classification="SNIa", classification_probability=1.0, sub_classification="SN Ia",
        classifier_name="spectroscopic", host_galaxy_redshift=0.05,
    )
    fake.files[day(1)] = csv_zip(row(type_=""))
    await cycle()
    assert stored(pg) == typed


async def test_a_blank_type_from_the_api_keeps_the_confidence(pg):
    add_object(pg, classification="SNIa", classification_probability=1.0)
    async with pg.sessionmaker()() as session:
        detail = {"objname": "2026abc", "ra": "10.5", "dec": "-20.5", "type": ""}
        assert await TNSIngestionService()._upsert_from_api(session, detail, "SN")
        await session.commit()
    assert stored(pg)[:2] == ("SNIa", 1.0)


# --- files that cannot be read ------------------------------------------------ #

@pytest.mark.parametrize("content, reason", [
    (csv_zip("a,b", header="Service unavailable"), "No header row"),
    (csv_zip(row(), header=HEADER.replace('"ra"', '"right_ascension"')), "no column ra"),
    (csv_zip(row(), filename="readme.txt"), "no CSV file"),
    (b"<html>Down for maintenance</html>", "not a zip file"),
], ids=["no header", "renamed column", "no csv", "not a zip"])
async def test_an_unreadable_file_is_failed_and_asked_for_again(
    pg, fake, cycle, content, reason
):
    complete(pg, 2, 3, 4, 5, 6, 7)
    fake.files[day(1)] = content
    await cycle()
    assert statuses(pg, day(1)) == ["failed"]
    assert reason in pg.scalar("SELECT error_message FROM ingestion_log WHERE status = 'failed'")
    assert await cycle(NOW + timedelta(minutes=15)) == [day(1)]


async def test_a_file_with_a_header_and_no_rows_is_completed(pg, fake, cycle):
    fake.files[day(1)] = csv_zip()
    await cycle()
    assert statuses(pg, day(1)) == ["completed"]
