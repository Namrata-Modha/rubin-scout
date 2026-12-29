"""
What counts as the same detection: migration f4c8a1d7b350, the shared insert, and
every writer that goes through it. Runs on a real Postgres (see conftest.py).
"""

import importlib.util
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pandas as pd
import pytest
from sqlalchemy import text

from app.ingestion.alerce_service import AlerceIngestionService
from app.ingestion.detections import insert_detections
from app.ingestion.tns_service import TNSIngestionService, _parse_tns_date
from tests.conftest import BACKEND_DIR

BEFORE = "d8b2f4a96c13"
INDEXES = {"uq_detections_oid_candid", "uq_detections_oid_mjd_fid_band"}


def _indexes(db):
    rows = db.sql(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'detections' "
        "AND indexname LIKE 'uq_%'"
    )
    return {r[0] for r in rows}


def _add_object(db, oid="X1"):
    db.sql("INSERT INTO objects (oid, ra, dec) VALUES (%s, 1, 1)", (oid,))


def _add_detection(db, oid="X1", mjd=60000.5, candid=None, fid=None, band=None, mag=None):
    db.sql(
        "INSERT INTO detections (oid, mjd, detection_time, candid, fid, band, magpsf) "
        "VALUES (%s, %s, '2023-02-25 12:00+00', %s, %s, %s, %s)",
        (oid, mjd, candid, fid, band, mag),
    )


@pytest.fixture
def before(pg_unmigrated):
    """A database as production is today: one revision before the new indexes."""
    result = pg_unmigrated.alembic("upgrade", BEFORE)
    assert result.returncode == 0, result.stderr
    return pg_unmigrated


# --------------------------------------------------------------------------- #
# The migration                                                                #
# --------------------------------------------------------------------------- #

def test_upgrade_downgrade_upgrade_on_an_empty_database(pg):
    assert _indexes(pg) == INDEXES

    down = pg.alembic("downgrade", BEFORE)
    assert down.returncode == 0, down.stderr
    assert _indexes(pg) == set()

    up = pg.alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr
    assert _indexes(pg) == INDEXES


def test_upgrade_deletes_600_repeated_frbs_and_keeps_real_rows(before):
    before.sql(
        "INSERT INTO objects (oid, ra, dec) SELECT 'FRB' || n, 1, 1 FROM generate_series(1, 600) n"
    )
    for _ in range(2):  # two CHIME runs of the old code
        before.sql(
            "INSERT INTO detections (oid, mjd, detection_time) "
            "SELECT 'FRB' || n, 58000 + n, '2018-07-25+00' FROM generate_series(1, 600) n"
        )
    # Two TNS filters at one instant, and two ALeRCE rows that share
    # (oid, mjd, fid) but not candid. None of these are copies.
    _add_object(before, "SN2026a")
    _add_detection(before, "SN2026a", band="g", mag=18.0)
    _add_detection(before, "SN2026a", band="r", mag=17.5)
    _add_object(before, "ZTF1")
    _add_detection(before, "ZTF1", candid=1, fid=1, band="g")
    _add_detection(before, "ZTF1", candid=2, fid=1, band="g")

    result = before.alembic("upgrade", "head")

    assert result.returncode == 0, result.stderr
    assert "Deleted 600 repeated detections" in result.stderr
    assert _indexes(before) == INDEXES
    assert before.scalar("SELECT count(*) FROM detections WHERE oid LIKE 'FRB%%'") == 600
    assert before.scalar("SELECT max(id) FROM detections WHERE oid LIKE 'FRB%%'") == 600
    assert before.scalar("SELECT count(*) FROM detections WHERE oid = 'SN2026a'") == 2
    assert before.scalar("SELECT count(*) FROM detections WHERE oid = 'ZTF1'") == 2


def test_upgrade_stops_on_repeated_candids_and_changes_nothing(before):
    _add_object(before)
    _add_detection(before, candid=7)
    _add_detection(before, candid=7)
    _add_detection(before)
    _add_detection(before)

    result = before.alembic("upgrade", "head")

    assert result.returncode != 0
    assert "1 (oid, candid) pair(s) appear more than once" in result.stderr
    assert before.scalar("SELECT count(*) FROM detections") == 4
    assert _indexes(before) == set()


def test_upgrade_stops_rather_than_delete_a_different_measurement(before):
    """Same object, time and band, two magnitudes: not a copy."""
    _add_object(before)
    _add_detection(before, band="g", mag=18.0)
    _add_detection(before, band="g", mag=18.4)

    result = before.alembic("upgrade", "head")

    assert result.returncode != 0
    assert "hold different values" in result.stderr
    assert before.scalar("SELECT count(*) FROM detections") == 2


def test_upgrade_refuses_a_timescale_hypertable_with_an_explanation(before):
    if not before.scalar(
        "SELECT count(*) FROM pg_available_extensions WHERE name = 'timescaledb'"
    ):
        pytest.skip("this Postgres has no TimescaleDB")
    before.sql("CREATE EXTENSION IF NOT EXISTS timescaledb")
    before.sql("ALTER TABLE detections DROP CONSTRAINT detections_pkey")
    before.sql("SELECT create_hypertable('detections', 'detection_time')")

    result = before.alembic("upgrade", "head")

    assert result.returncode != 0
    assert "TimescaleDB hypertable" in result.stderr


def test_init_sql_creates_the_same_two_indexes(pg_unmigrated, pg):
    if not pg.scalar("SELECT count(*) FROM pg_available_extensions WHERE name = 'timescaledb'"):
        pytest.skip("init.sql needs TimescaleDB, which this Postgres does not have")
    pg_unmigrated.sql((BACKEND_DIR / "sql" / "init.sql").read_text(encoding="utf-8"))

    def definitions(db):
        rows = db.sql(
            "SELECT indexdef FROM pg_indexes WHERE indexname LIKE 'uq_detections%' ORDER BY 1"
        )
        return [r[0] for r in rows]

    assert len(definitions(pg)) == 2
    assert definitions(pg_unmigrated) == definitions(pg)


def test_model_indexes_match_the_migration(pg):
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex

    from app.models.models import Detection

    def normalise(sql):
        sql = sql.replace("public.", "").replace("USING btree ", "")
        return re.sub(r"[()\s]+", " ", sql).strip().lower()

    declared = {
        normalise(str(CreateIndex(i).compile(dialect=postgresql.dialect())))
        for i in Detection.__table__.indexes
        if i.name in INDEXES
    }
    actual = {
        normalise(r[0])
        for r in pg.sql("SELECT indexdef FROM pg_indexes WHERE indexname LIKE 'uq_detections%'")
    }
    assert declared == actual


# --------------------------------------------------------------------------- #
# The shared insert                                                            #
# --------------------------------------------------------------------------- #

def _row(**over):
    row = {"oid": "X1", "candid": None, "mjd": 60000.5, "fid": None, "band": None,
           "detection_time": _parse_tns_date("2023-02-25 12:00:00")}
    return {**row, **over}


async def test_insert_skips_repeats_and_leaves_the_transaction_usable(pg):
    _add_object(pg)
    async with pg.sessionmaker()() as session:
        first = await insert_detections(session, [
            _row(), _row(),                        # a repeat in one batch
            _row(band="g"), _row(band="r"),        # two bands, one mjd
            _row(candid=1, fid=1), _row(candid=1, fid=1),
            _row(candid=2, fid=1),                 # same mjd and fid, other candid
        ])
        again = await insert_detections(session, [_row(), _row(candid=1, fid=1)])
        await session.execute(text("UPDATE objects SET n_detections = 5"))
        await session.commit()

    assert (first, again) == (5, 0)
    assert pg.scalar("SELECT count(*) FROM detections") == 5
    assert pg.scalar("SELECT n_detections FROM objects") == 5


async def test_insert_fails_loudly_without_the_index(pg):
    _add_object(pg)
    pg.sql("DROP INDEX uq_detections_oid_mjd_fid_band")
    async with pg.sessionmaker()() as session:
        with pytest.raises(Exception, match="no unique or exclusion constraint"):
            await insert_detections(session, [_row()])


# --------------------------------------------------------------------------- #
# The writers: a repeated row must not lose the run or the good rows           #
# --------------------------------------------------------------------------- #

async def test_alerce_repeat_does_not_roll_back_good_rows(pg):
    _add_object(pg, "ZTF1")
    det = {"candid": "11", "mjd": 60000.5, "fid": 1, "magpsf": 18.0, "sigmapsf": 0.1,
           "ra": 1.0, "dec": 1.0, "isdiffpos": 1, "rb": 0.9}
    service = AlerceIngestionService()
    service.client = SimpleNamespace(
        query_detections=lambda *a, **k: pd.DataFrame([det, det, {**det, "candid": "12"}])
    )
    async with pg.sessionmaker()() as session:
        for _ in range(2):
            await service._store_detections(session, "ZTF1")
            await session.commit()

    assert pg.sql("SELECT candid, band FROM detections ORDER BY 1") == [(11, "g"), (12, "g")]


async def test_tns_photometry_repeat_does_not_roll_back_good_rows(pg):
    _add_object(pg, "SN2026a")

    def point(name, mag):
        return {"obsdate": "2026-12-01 01:02:03", "magnitude": mag, "e_magnitude": 0.1,
                "filters": {"name": name}}

    service = TNSIngestionService()
    service._get_object_detail = AsyncMock(return_value={"photometry": [
        point("g-ZTF", 18.0), point("g-ZTF", 18.0), point("r-ZTF", 17.5),
    ]})
    async with pg.sessionmaker()() as session:
        stored = await service._fetch_and_store_photometry(session, "2026a", "SN2026a")
        again = await service._fetch_and_store_photometry(session, "2026a", "SN2026a")
        await session.commit()

    assert (stored, again) == (2, 0)
    assert pg.sql("SELECT band FROM detections ORDER BY 1") == [("g",), ("r",)]


def _load_script(name, monkeypatch, sessionmaker):
    """Import a cron script. Both import names that no longer exist
    (app.database.async_session_maker, and models from the app.models package),
    so neither starts today; the names are supplied here to test their inserts."""
    import app.database
    import app.models
    from app.models import models

    monkeypatch.setattr(app.database, "async_session_maker", sessionmaker, raising=False)
    for attr in ("ClassificationProbability", "Detection", "Object"):
        monkeypatch.setattr(app.models, attr, getattr(models, attr), raising=False)
    spec = importlib.util.spec_from_file_location(name, BACKEND_DIR / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REPEATED_LIGHT_CURVE = pd.DataFrame([
    {"mjd": 60000.5, "fid": 1, "magpsf": 18.0, "sigmapsf": 0.1, "ra": 1.0, "dec": 1.0, "isdiffpos": "t"},
    {"mjd": 60000.5, "fid": 1, "magpsf": 18.0, "sigmapsf": 0.1, "ra": 1.0, "dec": 1.0, "isdiffpos": "t"},
    {"mjd": 60001.5, "fid": 2, "magpsf": 17.9, "sigmapsf": 0.1, "ra": 1.0, "dec": 1.0, "isdiffpos": "t"},
])


async def test_alerce_cron_repeat_does_not_roll_back_good_rows(pg, monkeypatch):
    maker = pg.sessionmaker()
    script = _load_script("ingest_alerce_cron", monkeypatch, maker)
    async with maker() as session:
        await script.store_object(
            session,
            {"oid": "ZTF1", "meanra": 1.0, "meandec": 1.0, "firstmjd": 60000.5,
             "lastmjd": 60001.5, "ndet": 3},
            REPEATED_LIGHT_CURVE,
            [],
        )
    assert pg.scalar("SELECT count(*) FROM objects") == 1
    assert pg.scalar("SELECT count(*) FROM detections") == 2


async def test_tns_cron_repeat_does_not_roll_back_good_rows(pg, monkeypatch):
    pg.sql("INSERT INTO objects (oid, ra, dec, broker_source, created_at) "
           "VALUES ('SN2026a', 1, 1, 'TNS', now() + interval '1 day')")
    script = _load_script("ingest_tns_cron", monkeypatch, pg.sessionmaker())
    monkeypatch.setattr(script, "Alerce", lambda: SimpleNamespace(
        query_objects=lambda **k: pd.DataFrame([{"oid": "ZTF1"}]),
        query_detections=lambda *a, **k: REPEATED_LIGHT_CURVE,
        query_probabilities=lambda *a, **k: None,
    ))
    await script.enrich_recent_objects()

    assert pg.scalar("SELECT count(*) FROM detections") == 2
    assert pg.scalar("SELECT n_detections FROM objects") == 3
