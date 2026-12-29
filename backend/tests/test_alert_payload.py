"""
Trimming raw_payload must not change anything the site shows
(app/utils/alert_payload.py).
"""

import inspect
import re

import pytest
from httpx import ASGITransport, AsyncClient
from psycopg2.extras import Json

from app.api import alerts_live
from app.api.alerts_live import _extract_lsst_fields, _extract_payload_fields, _extract_ztf_fields
from app.ingestion.fink_service import FinkIngestionService
from app.ingestion.lsst_service import LsstFinkIngestionService
from app.utils.alert_payload import LSST_KEPT_KEYS, ZTF_KEPT_KEYS, trim_payload
from tests.fink_samples import LSST_IN_TNS, LSST_SN, ZTF_SN

SAMPLES = [
    pytest.param(LSST_SN, "lsst_fink", LSST_KEPT_KEYS, id="lsst-sn"),
    pytest.param(LSST_IN_TNS, "lsst_fink", LSST_KEPT_KEYS, id="lsst-in-tns"),
    pytest.param(ZTF_SN, "ztf_fink", ZTF_KEPT_KEYS, id="ztf-sn"),
]

# Stored for later checks, not shown on the site.
KEPT_BUT_NOT_SHOWN = {"f:clf_cats_class", "r:timeProcessedMjdTai"}


@pytest.mark.parametrize("alert, alert_type, kept", SAMPLES)
def test_trimmed_payload_shows_the_same_fields(alert, alert_type, kept):
    trimmed = trim_payload(alert, kept)

    assert len(trimmed) < len(alert) / 2
    full_fields = _extract_payload_fields(alert, alert_type)
    trimmed_fields = _extract_payload_fields(trimmed, alert_type)
    assert trimmed_fields.keys() == full_fields.keys()
    for name in full_fields:
        assert trimmed_fields[name] == full_fields[name], name


class _RecordingPayload(dict):
    """Remembers every key it is asked for."""

    def __init__(self, data):
        super().__init__(data)
        self.read = set()

    def get(self, key, default=None):
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.read.add(key)
        return super().__getitem__(key)


@pytest.mark.parametrize("extract, samples, kept", [
    (_extract_lsst_fields, [LSST_SN, LSST_IN_TNS], LSST_KEPT_KEYS),
    (_extract_ztf_fields, [ZTF_SN], ZTF_KEPT_KEYS),
], ids=["lsst", "ztf"])
def test_every_field_the_page_reads_is_kept(extract, samples, kept):
    """Fails if an extractor starts reading a field that is not stored."""
    read = set()
    for sample in samples:
        payload = _RecordingPayload(sample)
        extract(payload)
        read |= payload.read
    # A read inside a branch these samples do not reach still shows in the source.
    read |= set(re.findall(r"""["']([a-z]:\w+)["']""", inspect.getsource(extract)))

    assert read - kept == set(), "add these to app/utils/alert_payload.py"
    assert kept - read == KEPT_BUT_NOT_SHOWN & kept, "kept but no longer read"


def test_missing_values_are_dropped_and_everything_else_is_untouched():
    trimmed = trim_payload({
        "f:clf_cats_score": -1.0,           # "not scored"
        "f:clf_earlySNIa_score": 0.0,
        "r:snr": 0,
        "r:band": "nan",                    # only f:xm_* strings can mean "absent"
        "r:psfFlux": None,
        "f:xm_simbad_otype": "Fail",
        "f:xm_tns_fullname": " NaN ",
        "f:xm_tns_type": "",
        "f:xm_vsx_Type": " EW ",
        "f:xm_tns_redshift": 0.0,
        "r:apFlux": 12.0,                   # not listed
    }, LSST_KEPT_KEYS)

    assert trimmed == {
        "f:clf_cats_score": -1.0,
        "f:clf_earlySNIa_score": 0.0,
        "r:snr": 0,
        "r:band": "nan",
        "f:xm_vsx_Type": " EW ",
        "f:xm_tns_redshift": 0.0,
    }


# --------------------------------------------------------------------------- #
# Saved and read back through the real code, on a real Postgres                #
# --------------------------------------------------------------------------- #

async def _save(maker, alert, alert_type):
    service, label = (
        (LsstFinkIngestionService(), "in_tns") if alert_type == "lsst_fink"
        else (FinkIngestionService(), "SN candidate")
    )
    async with maker() as session:
        source_id = await service._ensure_source(session)
        assert await service._insert_alert(session, alert, label, source_id) == 1
        await session.commit()


@pytest.mark.parametrize("alert, alert_type, kept", SAMPLES)
async def test_detail_response_is_the_same_for_a_trimmed_and_an_old_row(
    pg, monkeypatch, alert, alert_type, kept
):
    maker = pg.sessionmaker()
    await _save(maker, alert, alert_type)

    async def _db():
        async with maker() as session:
            yield session

    from app.main import app
    from app.security import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setitem(app.dependency_overrides, alerts_live.get_db, _db)
    external_id = pg.scalar("SELECT external_id FROM alerts_live")

    async def detail():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            response = await c.get(f"/api/live-alerts/live/{external_id}")
        assert response.status_code == 200
        return response.json()

    trimmed_bytes = pg.scalar("SELECT pg_column_size(raw_payload) FROM alerts_live")
    from_trimmed = await detail()
    assert set(pg.scalar("SELECT raw_payload FROM alerts_live")) <= kept

    pg.sql("UPDATE alerts_live SET raw_payload = %s", (Json(alert),))  # as stored before
    full_bytes = pg.scalar("SELECT pg_column_size(raw_payload) FROM alerts_live")

    assert from_trimmed == await detail()
    assert trimmed_bytes < full_bytes / 2


async def test_scores_and_dates_come_from_the_full_alert(pg):
    await _save(pg.sessionmaker(), LSST_IN_TNS, "lsst_fink")
    external_id, score, ra, detected = pg.sql(
        "SELECT external_id, classification_score, ra, detected_at FROM alerts_live"
    )[0]
    assert external_id == str(LSST_IN_TNS["r:diaSourceId"])  # not a kept payload field
    assert score == LSST_IN_TNS["f:clf_cats_score"]
    assert ra == LSST_IN_TNS["r:ra"]
    assert detected is not None
