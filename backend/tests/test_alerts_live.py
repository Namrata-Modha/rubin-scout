"""
Tests for backend/app/api/alerts_live.py.

Coverage:
  1. _extract_payload_fields() pure function
  2. GET /api/alerts/live
  3. GET /api/alerts/live/classifications
  4. GET /api/live-alerts/live/{external_id}
  5. GET /api/alerts/live/status

No real database or HTTP calls — DB sessions are replaced with AsyncMock via
dependency_overrides, following the same pattern as test_api.py.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.alerts_live import _extract_payload_fields, _snr_explanation
from app.database import get_db
from app.main import app

# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def anyio_backend():
    return "asyncio"


# Realistic raw_payload that mirrors what Fink returns after stripping lc blobs
SAMPLE_PAYLOAD = {
    "i:objectId":          "ZTF26aavkpsy",
    "i:ra":                266.6954038,
    "i:dec":               -24.0619362,
    "i:jd":                2461198.9190741,
    "i:magpsf":            18.291412,
    "i:sigmapsf":          0.10690412,
    "i:magzpsci":          26.1,
    "i:diffmaglim":        20.5,
    "i:rb":                0.98,
    "i:drb":               0.9999578,
    "i:classtar":          0.12,
    "i:distnr":            2.34,
    "i:magnr":             19.5,
    "i:ndethist":          6,
    "i:nmtchps":           3,
    "v:classification":    "SN candidate",
    "v:constellation":     "Sagittarius",
    "v:firstdate":         "2026-05-09 09:31:21.999",
    "v:lastdate":          "2026-06-07 10:03:28.002",
    "v:lapse":             29.022,
    "d:snn_sn_vs_all":     0.4815805554,
    "d:snn_snia_vs_nonia": 0.7524275184,
    "d:rf_kn_vs_nonkn":    0.0,
    "d:slsn_score":        0.01,
    "d:cdsxmatch":         "Unknown",
    "d:tns":               "",
    "d:vsx":               "",
    "d:mangrove_2MASS_name":     "",
    "d:mangrove_HyperLEDA_name": "",
    "d:mangrove_lum_dist": None,
}


def _make_alert_row(
    external_id="3444419073915015052",
    classification="SN candidate",
    raw_payload=None,
):
    """Return a MagicMock that looks like an AlertLive ORM row."""
    row = MagicMock()
    row.id = 1
    row.external_id = external_id
    row.ra = 266.695
    row.dec = -24.062
    row.alert_type = "ztf_fink"
    row.classification = classification
    row.classification_score = 0.48
    row.jd = 2461198.919
    row.detected_at = None   # endpoint guards with `if row.detected_at`
    row.ingested_at = None
    row.oid = None
    row.raw_payload = raw_payload if raw_payload is not None else SAMPLE_PAYLOAD
    return row


def _make_class_row(classification, count, alert_type="ztf_fink"):
    """Return a MagicMock that looks like a SQLAlchemy Row with named columns."""
    row = MagicMock()
    row.classification = classification
    row.alert_type = alert_type
    row.count = count
    return row


# ── 1. _extract_payload_fields — pure function tests ─────────────────────────

class TestExtractPayloadFields:
    """_extract_payload_fields must map Fink raw_payload keys to typed groups."""

    EXPECTED_KEYS = {
        # "survey" is the discriminator the detail page dispatches on; every
        # extraction now returns it.
        "survey",
        "coords", "photometry", "classification_scores",
        "context", "crossmatch", "host", "object_id",
    }

    def test_returns_all_expected_top_level_keys(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        assert set(result.keys()) == self.EXPECTED_KEYS

    def test_coords_populated_from_full_payload(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        assert result["coords"]["ra"]  == pytest.approx(266.6954038)
        assert result["coords"]["dec"] == pytest.approx(-24.0619362)
        assert result["coords"]["jd"]  == pytest.approx(2461198.9190741)

    def test_photometry_populated_from_full_payload(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        phot = result["photometry"]
        assert phot["magpsf"]   == pytest.approx(18.291412)
        assert phot["sigmapsf"] == pytest.approx(0.10690412)
        assert phot["rb"]       == pytest.approx(0.98)
        assert phot["drb"]      == pytest.approx(0.9999578)

    def test_classification_scores_populated(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        scores = result["classification_scores"]
        assert scores["snn_sn_vs_all"]    == pytest.approx(0.4815805554)
        assert scores["snn_snia_vs_nonia"] == pytest.approx(0.7524275184)
        assert scores["rf_kn_vs_nonkn"]   == pytest.approx(0.0)
        assert scores["slsn_score"]        == pytest.approx(0.01)

    def test_context_populated(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        ctx = result["context"]
        assert ctx["constellation"] == "Sagittarius"
        assert ctx["classification"] == "SN candidate"
        assert ctx["lapse"] == pytest.approx(29.022)

    def test_crossmatch_empty_strings_normalised_to_none(self):
        """Empty-string catalog fields (d:tns, d:vsx, etc.) must become None."""
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        xm = result["crossmatch"]
        assert xm["tns"] is None
        assert xm["vsx"] is None
        assert xm["mangrove_2MASS_name"] is None
        assert xm["mangrove_HyperLEDA_name"] is None

    def test_host_fields_populated(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        host = result["host"]
        assert host["classtar"]  == pytest.approx(0.12)
        assert host["distnr"]    == pytest.approx(2.34)
        assert host["ndethist"]  == 6
        assert host["nmtchps"]   == 3

    def test_object_id_extracted(self):
        result = _extract_payload_fields(SAMPLE_PAYLOAD)
        assert result["object_id"] == "ZTF26aavkpsy"

    def test_empty_dict_does_not_raise(self):
        """An empty payload must not raise — every field returns None."""
        result = _extract_payload_fields({})
        assert set(result.keys()) == self.EXPECTED_KEYS
        assert result["object_id"] is None
        assert result["coords"]["ra"] is None
        assert result["photometry"]["magpsf"] is None
        assert result["classification_scores"]["snn_sn_vs_all"] is None
        assert result["context"]["constellation"] is None
        assert result["crossmatch"]["cdsxmatch"] is None
        assert result["host"]["classtar"] is None

    def test_missing_optional_fields_return_none_not_keyerror(self):
        """Partial payload must not raise KeyError for any missing field."""
        partial = {"i:ra": 10.0, "i:dec": -5.0}  # most keys absent
        result = _extract_payload_fields(partial)
        # Present fields map through
        assert result["coords"]["ra"] == pytest.approx(10.0)
        # Absent fields are None
        assert result["coords"]["jd"] is None
        assert result["photometry"]["magpsf"] is None
        assert result["host"]["ndethist"] is None


# ── 2. GET /api/alerts/live ───────────────────────────────────────────────────

@pytest.mark.anyio
async def test_live_alerts_returns_200_with_correct_shape():
    """/api/alerts/live returns the expected envelope with empty results."""
    # execute() called twice: once for count (scalar_one), once for rows (scalars().all())
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0

    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, rows_result])

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live")
        assert response.status_code == 200
        data = response.json()
        assert "alerts" in data
        assert "total" in data
        assert "limit" in data
        assert "offset" in data
        assert data["alerts"] == []
        assert data["total"] == 0
        assert data["limit"] == 50   # default
        assert data["offset"] == 0   # default
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alerts_classification_filter_accepted():
    """?classification= is accepted and the endpoint returns 200."""
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, rows_result])

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/alerts/live",
                params={"classification": "SN candidate"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["alerts"] == []
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alerts_returns_alert_rows():
    """/api/alerts/live serialises AlertLive rows into the response."""
    mock_row = _make_alert_row()

    count_result = MagicMock()
    count_result.scalar_one.return_value = 1

    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = [mock_row]

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, rows_result])

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["alerts"]) == 1
        alert = data["alerts"][0]
        assert alert["external_id"] == "3444419073915015052"
        assert alert["classification"] == "SN candidate"
        assert "ra" in alert
        assert "dec" in alert
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alerts_alert_type_filter_accepted():
    """?alert_type= is accepted and the endpoint returns 200 -- the survey
    filter, analogous to ?classification=."""
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, rows_result])

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/alerts/live", params={"alert_type": "lsst_fink"}
            )
        assert response.status_code == 200
        data = response.json()
        assert data["alerts"] == []
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alerts_alert_type_filter_applies_to_query():
    """?alert_type= must actually be applied as a WHERE clause on both the
    count and row-fetch statements, not just accepted and ignored."""
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []

    captured_stmts = []

    async def _capture_execute(stmt):
        captured_stmts.append(stmt)
        return count_result if len(captured_stmts) == 1 else rows_result

    session = MagicMock()
    session.execute = AsyncMock(side_effect=_capture_execute)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/api/alerts/live", params={"alert_type": "lsst_fink"})
        assert len(captured_stmts) == 2
        for stmt in captured_stmts:
            compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
            assert "alert_type" in compiled
            assert "lsst_fink" in compiled
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alerts_pagination_params_respected():
    """limit and offset query params are reflected in the response envelope."""
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []

    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, rows_result])

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/alerts/live", params={"limit": 10, "offset": 20}
            )
        assert response.status_code == 200
        data = response.json()
        assert data["limit"] == 10
        assert data["offset"] == 20
    finally:
        app.dependency_overrides.pop(get_db, None)


# ── 3. GET /api/alerts/live/classifications ───────────────────────────────────

@pytest.mark.anyio
async def test_live_classifications_returns_200_with_correct_shape():
    """/api/alerts/live/classifications returns classifications array."""
    rows = [
        _make_class_row("SN candidate", 120),
        _make_class_row("Kilonova candidate", 30),
        _make_class_row("SLSN candidate", 15),
    ]
    result = MagicMock()
    result.all.return_value = rows

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live/classifications")
        assert response.status_code == 200
        data = response.json()
        assert "classifications" in data
        assert "total" in data
        assert len(data["classifications"]) == 3
        assert data["total"] == 165  # 120 + 30 + 15
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_classifications_items_have_required_keys():
    """Each classification item must have classification, alert_type, and
    count."""
    rows = [_make_class_row("SN candidate", 50, alert_type="ztf_fink")]
    result = MagicMock()
    result.all.return_value = rows

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live/classifications")
        data = response.json()
        item = data["classifications"][0]
        assert "classification" in item
        assert "alert_type" in item
        assert "count" in item
        assert item["classification"] == "SN candidate"
        assert item["alert_type"] == "ztf_fink"
        assert item["count"] == 50
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_classifications_returns_both_surveys_distinctly():
    """ZTF and LSST rows must each carry their own alert_type in the
    response -- the whole point of grouping by (alert_type, classification)
    instead of classification alone is that the two survey's incompatible
    vocabularies stay distinguishable rather than silently merged."""
    rows = [
        _make_class_row("SN candidate", 120, alert_type="ztf_fink"),
        _make_class_row("most_likely_sn", 40, alert_type="lsst_fink"),
    ]
    result = MagicMock()
    result.all.return_value = rows

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live/classifications")
        data = response.json()
        by_type = {item["alert_type"]: item for item in data["classifications"]}
        assert by_type["ztf_fink"]["classification"] == "SN candidate"
        assert by_type["ztf_fink"]["count"] == 120
        assert by_type["lsst_fink"]["classification"] == "most_likely_sn"
        assert by_type["lsst_fink"]["count"] == 40
        assert data["total"] == 160
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_classifications_groups_by_alert_type_and_classification():
    """The query sent to the DB must select and GROUP BY alert_type as well
    as classification -- not classification alone -- so this doesn't
    silently regress back to merging ZTF and LSST rows together."""
    result = MagicMock()
    result.all.return_value = []

    captured_stmts = []

    async def _capture_execute(stmt):
        captured_stmts.append(stmt)
        return result

    session = MagicMock()
    session.execute = AsyncMock(side_effect=_capture_execute)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/api/alerts/live/classifications")
        assert len(captured_stmts) == 1
        compiled = str(captured_stmts[0].compile(compile_kwargs={"literal_binds": True}))
        assert "alert_type" in compiled
        assert "GROUP BY" in compiled.upper()
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_classifications_empty_table():
    """Empty alerts_live returns empty classifications list with total 0."""
    result = MagicMock()
    result.all.return_value = []

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/alerts/live/classifications")
        data = response.json()
        assert data["classifications"] == []
        assert data["total"] == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


# ── 4. GET /api/live-alerts/live/{external_id} ────────────────────────────────

@pytest.mark.anyio
async def test_live_alert_detail_returns_200_with_payload_fields():
    """/api/live-alerts/live/{id} returns 200 with all payload sections."""
    mock_row = _make_alert_row(raw_payload=SAMPLE_PAYLOAD)

    result = MagicMock()
    result.scalar_one_or_none.return_value = mock_row

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/live-alerts/live/3444419073915015052"
            )
        assert response.status_code == 200
        data = response.json()

        # Core row fields
        assert data["external_id"] == "3444419073915015052"
        assert data["classification"] == "SN candidate"

        # All parsed payload sections must be present
        assert "coords" in data
        assert "photometry" in data
        assert "classification_scores" in data
        assert "context" in data
        assert "crossmatch" in data
        assert "host" in data
        assert "object_id" in data

        # Spot-check a few values
        assert data["coords"]["ra"] == pytest.approx(266.6954038)
        assert data["photometry"]["drb"] == pytest.approx(0.9999578)
        assert data["classification_scores"]["snn_sn_vs_all"] == pytest.approx(0.4815805554)
        assert data["context"]["constellation"] == "Sagittarius"
        assert data["object_id"] == "ZTF26aavkpsy"
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alert_detail_returns_404_when_not_found():
    """/api/live-alerts/live/{id} returns 404 for unknown external_id."""
    result = MagicMock()
    result.scalar_one_or_none.return_value = None

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/live-alerts/live/9999999999999999999"
            )
        assert response.status_code == 404
        data = response.json()
        assert "detail" in data
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_alert_detail_empty_raw_payload():
    """Detail endpoint handles a row with null/empty raw_payload gracefully."""
    mock_row = _make_alert_row(raw_payload={})

    result = MagicMock()
    result.scalar_one_or_none.return_value = mock_row

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/live-alerts/live/3444419073915015052"
            )
        assert response.status_code == 200
        data = response.json()
        # All payload sections present but values are None
        assert data["coords"]["ra"] is None
        assert data["photometry"]["magpsf"] is None
        assert data["object_id"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)


# ---------------------------------------------------------------------------
# LSST payload extraction
#
# ZTF and Rubin share alerts_live but not their schema: flux photometry
# instead of magnitudes, r:reliability instead of d:drb, per-catalog f:xm_*
# fields instead of a single d:cdsxmatch. _extract_payload_fields dispatches
# on alert_type so each survey gets semantic field names the page can render
# directly, with the flux conversion done here once rather than in JSX.
#
# NOTE: alerts_live held ZERO lsst_fink rows when this was written, so these
# assertions are built on SAMPLE_LSST_ALERT (trimmed from a real live alert)
# and field PRESENCE is unvalidated against a production payload.
# ---------------------------------------------------------------------------

from app.api.alerts_live import (  # noqa: E402
    _extract_lsst_fields,
    _flux_to_ab_magnitude,
)

LSST_ALERT = {
    "r:diaObjectId": 170587117485293571,
    "r:diaSourceId": 170666304474710105,
    "r:ra": 62.1275130736,
    "r:dec": -48.5188143359,
    "r:midpointMjdTai": 61235.4191836794,
    "r:band": "i",
    "r:snr": 61.19352,
    "r:psfFlux": -6577.8823,
    "r:psfFluxErr": 734.8993,
    "r:reliability": 0.5290438,
    "r:reliabilityVersion": "0.3",
    "f:clf_cats_class": 11,
    "f:clf_cats_score": 0.9792307,
    "f:clf_earlySNIa_score": -1.0,
    "f:clf_snnSnVsOthers_score": 0.77453464,
    "f:xm_simbad_otype": "Fail",
    "f:xm_tns_fullname": None,
}


# --- flux -> magnitude ------------------------------------------------------

def test_positive_flux_converts_with_the_lsst_zeropoint():
    """AB mag = 31.4 - 2.5*log10(F/nJy). 1 nJy is exactly the zeropoint."""
    assert _flux_to_ab_magnitude(1.0) == pytest.approx(31.4)
    # A factor of 100 in flux is exactly 5 magnitudes.
    assert _flux_to_ab_magnitude(100.0) == pytest.approx(26.4)


def test_negative_and_zero_flux_have_no_magnitude():
    """Difference flux is routinely negative -- the source is fainter than the
    template -- and has no magnitude. Must be None, never NaN."""
    assert _flux_to_ab_magnitude(-6577.8823) is None
    assert _flux_to_ab_magnitude(0.0) is None
    assert _flux_to_ab_magnitude(None) is None


# --- the two flux-sign branches --------------------------------------------

def test_negative_flux_reports_fading_without_a_magnitude():
    out = _extract_lsst_fields(LSST_ALERT)
    b = out["brightness"]
    assert b["magnitude"] is None
    assert b["trend"] == "fading"
    assert "dimmer than the reference image" in b["explanation"]
    assert b["flux_njy"] == -6577.8823


def test_positive_flux_reports_a_magnitude_and_brightening():
    out = _extract_lsst_fields({**LSST_ALERT, "r:psfFlux": 100.0})
    b = out["brightness"]
    assert b["magnitude"] == pytest.approx(26.4)
    assert b["trend"] == "brightening"
    assert "lower number means a brighter source" in b["explanation"]


@pytest.mark.parametrize("flux,start", [
    (100.0, "Brighter than the reference image. Magnitude runs backwards: a lower number"),
    (-100.0, "Fading: currently dimmer than the reference image."),
])
def test_flux_explanations_have_no_em_dash(flux, start):
    text = _extract_lsst_fields({**LSST_ALERT, "r:psfFlux": flux})["brightness"]["explanation"]
    assert text.startswith(start)
    assert "\u2014" not in text


def test_snr_is_reported_regardless_of_flux_sign():
    """SNR is the detection-confidence number and must survive either branch."""
    for flux in (-6577.8823, 100.0):
        b = _extract_lsst_fields({**LSST_ALERT, "r:psfFlux": flux})["brightness"]
        assert b["snr"] == pytest.approx(61.19352)
        assert b["snr_explanation"] == "Far above random noise."


@pytest.mark.parametrize("snr,text", [
    (None, None),
    (4.9, "Close to random noise, so treat it with caution."),
    (5, "Above random noise, and above the usual reporting threshold."),
    (10, "Well above random noise."),
    (20, "Far above random noise."),
])
def test_snr_text_speaks_of_noise_and_never_of_a_real_detection(snr, text):
    assert _snr_explanation(snr) == text


# --- omission rather than empty rendering -----------------------------------

def test_unscored_classifiers_are_omitted_not_zeroed():
    """Fink writes -1.0 for a classifier it did not run. That must disappear,
    not render as a 0% bar."""
    keys = {s["key"] for s in _extract_lsst_fields(LSST_ALERT)["classifier_scores"]}
    assert keys == {"cats", "snn_sn_vs_others"}   # early_snia was -1.0
    assert "early_snia" not in keys


def test_cats_score_carries_no_invented_class_label():
    """f:clf_cats_class is a bare integer with no documented taxonomy here, so
    the score is reported and the class index is not named."""
    out = _extract_lsst_fields(LSST_ALERT)
    cats = next(s for s in out["classifier_scores"] if s["key"] == "cats")
    assert cats["value"] == pytest.approx(0.9792307)
    assert "11" not in cats["label"]
    assert json.dumps(out).find("clf_cats_class") == -1


# f:xm_* shapes below mirror real production lsst_fink rows (2,122 sampled
# 2026-11-02). Most rows look like XM_MOSTLY_ABSENT: SIMBAD and Gaia name are
# "Fail", the catalog tag columns are "nan" or null, VarFlag is a constant "0".
XM_MOSTLY_ABSENT = {
    "f:xm_simbad_otype": "Fail",
    "f:xm_gaiadr3_DR3Name": "Fail",
    "f:xm_gaiadr3_Plx": None,
    "f:xm_gaiadr3_e_Plx": None,
    "f:xm_gaiadr3_VarFlag": "0",
    "f:xm_legacydr8_zphot": None,
    "f:xm_legacydr8_e_zphot": None,
    "f:xm_legacydr8_fqual": None,
    "f:xm_legacydr8_pstar": None,
    "f:xm_tns_fullname": "nan",
    "f:xm_tns_type": "nan",
    "f:xm_tns_redshift": None,
    "f:xm_vsx_Type": "nan",
    "f:xm_gcvs_type": "nan",
    "f:xm_spicy_class": None,
    "f:xm_x3hsp_type": "nan",
    "f:xm_x4lac_type": None,
    "f:xm_mangrove_2MASS_name": None,
    "f:xm_mangrove_HyperLEDA_name": None,
    "f:xm_mangrove_lum_dist": None,
    "f:xm_mangrove_ang_dist": None,
}

# A populated row: TNS match with type/redshift plus a Mangrove host galaxy.
XM_POPULATED = {
    **XM_MOSTLY_ABSENT,
    "f:xm_tns_fullname": "AT 2018dhf",
    "f:xm_tns_type": "SN Ia",
    "f:xm_tns_redshift": 0.021558,
    "f:xm_vsx_Type": "EW",
    "f:xm_mangrove_2MASS_name": "23003255-1450003",
    "f:xm_mangrove_HyperLEDA_name": "1129384.0",
    "f:xm_mangrove_lum_dist": 101.91697,
    "f:xm_mangrove_ang_dist": 115.322464,
}


def _xm(payload):
    return {m["key"]: m for m in _extract_lsst_fields({**LSST_ALERT, **payload}).get("crossmatch", [])}


def test_failed_nan_and_empty_crossmatches_are_omitted_entirely():
    """A mostly-Fail/nan real row must drop the whole section, not render
    dashes -- and the constant VarFlag "0" must not count as a match."""
    assert "crossmatch" not in _extract_lsst_fields({**LSST_ALERT, **XM_MOSTLY_ABSENT})


def test_none_empty_string_fail_and_nan_are_all_absent():
    for sentinel in (None, "", "Fail", "nan", "  nan ", float("nan")):
        assert _xm({"f:xm_tns_fullname": sentinel}) == {}, sentinel


def test_populated_crossmatches_use_the_real_key_names():
    xm = _xm(XM_POPULATED)
    assert xm["tns_name"]["value"] == "AT 2018dhf"
    assert xm["tns_type"]["value"] == "SN Ia"
    assert xm["tns_redshift"]["value"] == "0.021558"
    assert xm["vsx_type"]["value"] == "EW"   # f:xm_vsx_Type, capital T
    assert xm["mangrove_2mass"]["value"] == "23003255-1450003"
    assert xm["mangrove_lum_dist"]["value"] == "101.9 Mpc"
    # Unit unconfirmed, so the angular distance is never displayed.
    assert "mangrove_ang_dist" not in xm
    assert "f:xm_mangrove_ang_dist" not in json.dumps(
        _extract_lsst_fields({**LSST_ALERT, **XM_POPULATED})
    )


def test_hyperleda_float_string_is_shown_as_an_integer():
    assert _xm(XM_POPULATED)["mangrove_hyperleda"]["value"] == "1129384"
    assert _xm({"f:xm_mangrove_HyperLEDA_name": "194914"})["mangrove_hyperleda"]["value"] == "194914"


def test_varflag_is_never_reported():
    out = json.dumps(_extract_lsst_fields({**LSST_ALERT, **XM_POPULATED}))
    assert "VarFlag" not in out


def test_old_wrong_keys_are_not_read():
    """f:xm_gaia_class / f:xm_ls_class / f:xm_vsx_type do not exist in real
    payloads; a stale key must not produce a field."""
    assert _xm({"f:xm_gaia_class": "STAR", "f:xm_ls_class": "PSF", "f:xm_vsx_type": "EW"}) == {}


def test_simbad_gaia_and_legacy_appear_when_their_data_does():
    """They are Fail/null on every row today (an upstream lookup problem), but
    must render as soon as real values arrive."""
    xm = _xm({
        "f:xm_simbad_otype": "EclBin",
        "f:xm_gaiadr3_DR3Name": "Gaia DR3 123",
        "f:xm_gaiadr3_Plx": 1.25,
        "f:xm_legacydr8_zphot": 0.31,
        "f:xm_legacydr8_pstar": 0.02,
    })
    assert xm["simbad_otype"]["value"] == "EclBin"
    assert xm["gaia_name"]["value"] == "Gaia DR3 123"
    assert xm["gaia_parallax"]["value"] == "1.25 mas"
    assert xm["legacy_zphot"]["value"] == "0.31"
    assert xm["legacy_pstar"]["value"] == "0.02"


def test_missing_reliability_omits_the_quality_section():
    payload = {k: v for k, v in LSST_ALERT.items() if k != "r:reliability"}
    assert "quality" not in _extract_lsst_fields(payload)


def test_an_almost_empty_payload_does_not_raise():
    """Field presence varies between Fink schema revisions; nothing here may
    depend on a key existing."""
    out = _extract_lsst_fields({"r:diaObjectId": 1})
    assert out["survey"] == "lsst_fink"
    assert out["brightness"]["magnitude"] is None
    assert "quality" not in out
    assert "classifier_scores" not in out


def test_mjd_converts_to_jd_by_the_exact_identity():
    out = _extract_lsst_fields(LSST_ALERT)
    assert out["coords"]["jd"] == pytest.approx(61235.4191836794 + 2400000.5)
    assert out["coords"]["mjd"] == pytest.approx(61235.4191836794)


# --- dispatch, and ZTF left exactly as it was -------------------------------

def test_dispatch_routes_lsst_and_defaults_to_ztf():
    assert _extract_payload_fields(LSST_ALERT, "lsst_fink")["survey"] == "lsst_fink"
    assert _extract_payload_fields({}, "ztf_fink")["survey"] == "ztf_fink"
    # Unknown or missing alert_type keeps the pre-existing ZTF behaviour.
    assert _extract_payload_fields({}, None)["survey"] == "ztf_fink"
    assert _extract_payload_fields({})["survey"] == "ztf_fink"


def test_ztf_extraction_output_is_unchanged():
    """The ZTF shape every existing caller depends on, other than the added
    `survey` discriminator."""
    ztf = {
        "i:objectId": "ZTF26aavemst", "i:ra": 1.0, "i:dec": 2.0, "i:jd": 3.0,
        "i:magpsf": 18.5, "i:sigmapsf": 0.1, "i:drb": 0.99,
        "d:snn_sn_vs_all": 0.9, "d:cdsxmatch": "SN", "v:classification": "SN candidate",
        "i:classtar": 0.5,
    }
    out = _extract_payload_fields(ztf, "ztf_fink")
    assert out["coords"] == {"ra": 1.0, "dec": 2.0, "jd": 3.0}
    assert out["photometry"]["magpsf"] == 18.5
    assert out["photometry"]["drb"] == 0.99
    assert out["classification_scores"]["snn_sn_vs_all"] == 0.9
    assert out["crossmatch"]["cdsxmatch"] == "SN"
    assert out["host"]["classtar"] == 0.5
    assert out["object_id"] == "ZTF26aavemst"
    # LSST-only keys must not leak into a ZTF payload.
    for absent in ("brightness", "quality", "classifier_scores"):
        assert absent not in out


# ---------------------------------------------------------------------------
# Schema: the detected_at index
#
# GET /api/alerts/live orders by detected_at DESC. This test pins what the
# model declares. That the declaration matches migration d8b2f4a96c13 was
# verified once against a real Postgres, not on every run.
# ---------------------------------------------------------------------------

def test_alert_live_model_declares_the_detected_at_index():
    from app.models.models import AlertLive

    by_name = {ix.name: ix for ix in AlertLive.__table__.indexes}

    assert "ix_alerts_live_detected_at" in by_name
    assert [c.name for c in by_name["ix_alerts_live_detected_at"].columns] == ["detected_at"]
    # Plain btree and non-unique: a unique index would reject legitimate
    # alerts that share a detection timestamp.
    assert by_name["ix_alerts_live_detected_at"].unique is False


# ── 5. GET /api/alerts/live/status ────────────────────────────────────────────

def _make_status_row(name, last_ingested_at, alerts_last_24h, last_checked_at=None):
    row = MagicMock()
    row.name = name
    row.last_ingested_at = last_ingested_at
    row.last_checked_at = last_checked_at
    row.alerts_last_24h = alerts_last_24h
    return row


async def _get_status(rows, captured=None):
    """GET /api/alerts/live/status against a fake session returning ``rows``."""
    result = MagicMock()
    result.all.return_value = rows

    async def _execute(stmt):
        if captured is not None:
            captured.append(stmt)
        return result

    session = MagicMock()
    session.execute = AsyncMock(side_effect=_execute)

    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/api/alerts/live/status")
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.anyio
async def test_live_status_returns_both_sources_with_time_and_count():
    rows = [
        _make_status_row("fink_lsst", datetime(2026, 12, 17, 7, 39, tzinfo=timezone.utc), 12),
        _make_status_row("fink_ztf", datetime(2026, 12, 17, 10, 2, tzinfo=timezone.utc), 340),
    ]
    response = await _get_status(rows)
    assert response.status_code == 200
    by_source = {s["source"]: s for s in response.json()["sources"]}
    assert set(by_source) == {"fink_lsst", "fink_ztf"}
    assert by_source["fink_lsst"]["last_ingested_at"] == "2026-12-17T07:39:00+00:00"
    assert by_source["fink_lsst"]["alerts_last_24h"] == 12
    assert by_source["fink_ztf"]["last_ingested_at"] == "2026-12-17T10:02:00+00:00"
    assert by_source["fink_ztf"]["alerts_last_24h"] == 340


@pytest.mark.anyio
async def test_live_status_source_with_no_rows_is_null_and_zero():
    rows = [
        _make_status_row("fink_lsst", None, 0),
        _make_status_row("fink_ztf", datetime(2026, 12, 17, 10, 2, tzinfo=timezone.utc), 5),
    ]
    response = await _get_status(rows)
    by_source = {s["source"]: s for s in response.json()["sources"]}
    assert by_source["fink_lsst"]["last_ingested_at"] is None
    assert by_source["fink_lsst"]["alerts_last_24h"] == 0


@pytest.mark.anyio
async def test_live_status_times_are_utc_iso_strings():
    """A non-UTC-aware value is converted to UTC; a naive one is read as UTC."""
    plus_two = timezone(timedelta(hours=2))
    rows = [
        _make_status_row("fink_lsst", datetime(2026, 12, 17, 9, 39, tzinfo=plus_two), 1),
        _make_status_row("fink_ztf", datetime(2026, 12, 17, 10, 2), 1),
    ]
    response = await _get_status(rows)
    by_source = {s["source"]: s for s in response.json()["sources"]}
    assert by_source["fink_lsst"]["last_ingested_at"] == "2026-12-17T07:39:00+00:00"
    assert by_source["fink_ztf"]["last_ingested_at"] == "2026-12-17T10:02:00+00:00"
    for source in by_source.values():
        parsed = datetime.fromisoformat(source["last_ingested_at"])
        assert parsed.utcoffset() == timedelta(0)


@pytest.mark.anyio
async def test_live_status_query_is_one_grouped_query_over_active_sources():
    """Inactive sources are excluded in SQL, and it is a single grouped query."""
    captured = []
    response = await _get_status([], captured)
    assert response.status_code == 200
    assert response.json() == {"sources": []}
    assert len(captured) == 1
    compiled = str(captured[0].compile(compile_kwargs={"literal_binds": True})).lower()
    assert "alert_sources.is_active is true" in compiled
    assert "group by alert_sources.name" in compiled
    assert "max(alerts_live.ingested_at)" in compiled
    assert "left outer join alerts_live" in compiled


def test_live_status_path_resolves_to_status_handler_not_oid_route():
    """/api/alerts/live/status must not be captured by /api/alerts/{oid} or
    /api/alerts/{oid}/visibility."""
    from starlette.routing import Match

    scope = {"type": "http", "method": "GET", "path": "/api/alerts/live/status"}
    full_matches = [
        route for route in app.router.routes if route.matches(scope)[0] == Match.FULL
    ]
    assert full_matches, "no route matched"
    assert full_matches[0].endpoint.__name__ == "get_live_status"
    assert all(r.path != "/api/alerts/{oid}" for r in full_matches[:1])


@pytest.mark.anyio
async def test_live_status_last_checked_at_is_utc_iso_or_null():
    plus_two = timezone(timedelta(hours=2))
    rows = [
        _make_status_row("fink_lsst", None, 0,
                         last_checked_at=datetime(2026, 12, 17, 9, 45, tzinfo=plus_two)),
        _make_status_row("fink_ztf", None, 0, last_checked_at=None),
    ]
    response = await _get_status(rows)
    by_source = {s["source"]: s for s in response.json()["sources"]}
    assert by_source["fink_lsst"]["last_checked_at"] == "2026-12-17T07:45:00+00:00"
    assert by_source["fink_ztf"]["last_checked_at"] is None


@pytest.mark.anyio
async def test_live_status_last_checked_at_uses_completed_runs_of_the_same_source_only():
    """The subquery counts only status 'completed' ingestion_log rows whose
    source equals alert_sources.name, so a newer partial or failed run cannot
    move last_checked_at. Still one round trip."""
    captured = []
    await _get_status([], captured)
    assert len(captured) == 1
    compiled = str(captured[0].compile(compile_kwargs={"literal_binds": True})).lower()
    assert "max(ingestion_log.completed_at)" in compiled
    assert "ingestion_log.status = 'completed'" in compiled
    assert "partial" not in compiled and "failed" not in compiled
    assert "ingestion_log.source = alert_sources.name" in compiled
