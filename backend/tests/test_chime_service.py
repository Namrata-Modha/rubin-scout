"""
Unit tests for app/ingestion/chime_service.py.
ChimeFRBIngestionService._extract_fields is a pure function, tested without a
database. The ingest() tests at the end use a real Postgres and a mocked VizieR.
"""
import io

import httpx
import pytest

from app.ingestion.chime_service import ChimeFRBIngestionService

service = ChimeFRBIngestionService()


def test_extract_valid_row():
    row = {
        "Name": "FRB20180725A",
        "RAJ2000": 106.5,
        "DEJ2000": -3.2,
        "DM": 716.6,
        "MJD400": 58324.0,
    }
    result = service._extract_fields(row)
    assert result is not None
    assert result["oid"] == "FRB20180725A"
    assert result["ra"] == pytest.approx(106.5)
    assert result["dec"] == pytest.approx(-3.2)
    assert result["dispersion_measure"] == pytest.approx(716.6)
    assert result["detection_time"] is not None


def test_extract_missing_name_returns_none():
    row = {"RAJ2000": 106.5, "DEJ2000": -3.2, "DM": 716.6, "MJD400": 58324.0}
    assert service._extract_fields(row) is None


def test_extract_zero_position_returns_none():
    row = {"Name": "FRB20180725A", "RAJ2000": 0.0, "DEJ2000": 0.0,
           "DM": 716.6, "MJD400": 58324.0}
    assert service._extract_fields(row) is None


def test_extract_nan_name_returns_none():
    row = {"Name": "nan", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "DM": 716.6, "MJD400": 58324.0}
    assert service._extract_fields(row) is None


def test_extract_missing_dm_still_works():
    row = {"Name": "FRB20180725A", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "MJD400": 58324.0}
    result = service._extract_fields(row)
    assert result is not None
    assert result["dispersion_measure"] is None


def test_extract_missing_mjd_still_works():
    row = {"Name": "FRB20180725A", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "DM": 716.6}
    result = service._extract_fields(row)
    assert result is not None
    assert result["detection_time"] is None


# ---------------------------------------------------------------------------
# Localization uncertainty columns (e_RAJ2000 / e_DEJ2000)
# ---------------------------------------------------------------------------

def test_extract_localization_uncertainty():
    row = {"Name": "FRB20180725A", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "e_RAJ2000": 0.25, "e_DEJ2000": 0.30, "DM": 716.6, "MJD400": 58324.0}
    result = service._extract_fields(row)
    assert result["ra_err_deg"] == pytest.approx(0.25)
    assert result["dec_err_deg"] == pytest.approx(0.30)


def test_extract_missing_uncertainty_returns_none():
    row = {"Name": "FRB20180725A", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "DM": 716.6, "MJD400": 58324.0}
    result = service._extract_fields(row)
    assert result["ra_err_deg"] is None
    assert result["dec_err_deg"] is None


def test_extract_nan_uncertainty_returns_none():
    row = {"Name": "FRB20180725A", "RAJ2000": 106.5, "DEJ2000": -3.2,
           "e_RAJ2000": float("nan"), "e_DEJ2000": float("nan"),
           "DM": 716.6, "MJD400": 58324.0}
    result = service._extract_fields(row)
    assert result["ra_err_deg"] is None
    assert result["dec_err_deg"] is None


# ---------------------------------------------------------------------------
# ingest() on a real Postgres (see conftest.py). VizieR is mocked.
# ---------------------------------------------------------------------------

def _votable(n: int) -> bytes:
    """A VOTable shaped like VizieR's J/ApJS/257/59/table2, with n bursts."""
    from astropy.table import Table

    table = Table({
        "Name": [f"FRB2018{i:04d}A" for i in range(n)],
        "RAJ2000": [10.0 + i / 10 for i in range(n)],
        "DEJ2000": [20.0] * n,
        "e_RAJ2000": [0.2] * n,
        "e_DEJ2000": [0.2] * n,
        "DM": [500.0] * n,
        "MJD400": [58324.123456 + i for i in range(n)],
    })
    out = io.BytesIO()
    table.write(out, format="votable")
    return out.getvalue()


async def _ingest(pg) -> int:
    async with pg.sessionmaker()() as session:
        return await ChimeFRBIngestionService().ingest(session)


def _last_run(pg):
    return pg.sql(
        "SELECT status, objects_ingested, error_message, completed_at >= started_at "
        "FROM ingestion_log WHERE source = 'chimefrb_catalog' ORDER BY id DESC LIMIT 1"
    )[0]


async def test_second_run_adds_no_detections(pg, httpx_mock):
    """The bug: every successful run stored all the bursts again."""
    httpx_mock.add_response(content=_votable(30), is_reusable=True)

    assert await _ingest(pg) == 30
    assert await _ingest(pg) == 30

    assert pg.scalar("SELECT count(*) FROM objects") == 30
    assert pg.scalar("SELECT count(*) FROM detections") == 30
    assert _last_run(pg) == ("completed", 30, None, True)


@pytest.mark.parametrize("response, reason", [
    ({"exception": httpx.ReadTimeout("")}, "VizieR download failed: ReadTimeout"),
    ({"status_code": 503}, "VizieR download failed: HTTPStatusError"),
    ({"content": b"<html>Service unavailable</html>"}, "VizieR response could not be read"),
    ({"content": _votable(0)}, "VizieR returned 0 rows"),
], ids=["timeout", "503", "not a table", "empty table"])
async def test_a_bad_download_is_logged_as_failed(pg, httpx_mock, response, reason):
    if "exception" in response:
        httpx_mock.add_exception(response["exception"])
    else:
        httpx_mock.add_response(**response)

    assert await _ingest(pg) == 0

    status, stored, error, _ = _last_run(pg)
    assert (status, stored) == ("failed", 0)
    assert reason in error
    assert pg.scalar("SELECT count(*) FROM ingestion_log") == 1


async def test_a_database_error_is_recorded_not_hidden(pg, httpx_mock):
    """The old `except Exception: pass` left the transaction aborted, and the
    failure row itself could not be written."""
    httpx_mock.add_response(content=_votable(3))
    pg.sql("ALTER TABLE detections ADD CONSTRAINT boom CHECK (mjd < 0)")

    assert await _ingest(pg) == 0

    status, _, error, _ = _last_run(pg)
    assert status == "failed"
    assert "boom" in error


async def test_manual_trigger_reports_a_failed_download(pg, httpx_mock, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.database import get_db
    from app.main import app
    from app.security import limiter, require_admin_key

    httpx_mock.add_response(status_code=503)
    monkeypatch.setattr(limiter, "enabled", False)
    maker = pg.sessionmaker()

    async def _db():
        async with maker() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, _db)
    monkeypatch.setitem(app.dependency_overrides, require_admin_key, lambda: True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/ingest/chime/trigger")

    assert response.status_code == 502
    assert response.json()["status"] == "failed"
    assert "VizieR download failed" in response.json()["error"]
