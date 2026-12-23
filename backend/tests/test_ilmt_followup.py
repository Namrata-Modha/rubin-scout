"""
Tests for the ILMT follow-up planner in app/api/alerts.py: the recommendation
rules (pure functions) and GET /api/ilmt/followup.

No database and no network: the session is a mock and SIMBAD hosts are faked.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import alerts as alerts_api
from app.api.alerts import _build_recommendation, _mjd_to_datetime
from app.database import get_db
from app.enrichment.crossmatch import EnrichmentService, SimbadUnavailable
from app.main import app

# ---------------------------------------------------------------------------
# _build_recommendation
# ---------------------------------------------------------------------------

def test_priority_followup_gw_coincidence():
    """A GW-coincident position should always yield PRIORITY_FOLLOWUP."""
    code, reason = _build_recommendation(
        ztf_history=[],
        simbad=None,
        gw_coincidence=[{"superevent_id": "GW231123"}],
        visibility={"observable": True},
        simbad_checked=True,
    )
    assert code == "PRIORITY_FOLLOWUP"
    assert reason  # non-empty explanation


def test_likely_known_known_qso():
    """Pre-existing QSO with no new activity → LIKELY_KNOWN."""
    code, reason = _build_recommendation(
        ztf_history=[{
            "pre_existing": True,
            "new_activity": False,
            "classification": "QSO",
        }],
        simbad={
            "name": "SDSS J123",
            "type": "QSO",
            "distance_arcsec": 2.1,
        },
        gw_coincidence=[],
        visibility={"observable": True},
        simbad_checked=True,
    )
    assert code == "LIKELY_KNOWN"
    assert reason


def test_needs_more_data_no_history():
    """No ZTF history, no SIMBAD → NEEDS_MORE_DATA."""
    code, reason = _build_recommendation(
        ztf_history=[],
        simbad=None,
        gw_coincidence=[],
        visibility={"observable": True},
        simbad_checked=True,
    )
    assert code == "NEEDS_MORE_DATA"
    assert reason


def test_priority_followup_new_kilonova():
    """New activity from a KN candidate → PRIORITY_FOLLOWUP."""
    code, reason = _build_recommendation(
        ztf_history=[{
            "pre_existing": False,
            "new_activity": True,
            "classification": "KN",
        }],
        simbad=None,
        gw_coincidence=[],
        visibility={"observable": True},
        simbad_checked=True,
    )
    assert code == "PRIORITY_FOLLOWUP"
    assert reason


def test_needs_more_data_not_observable():
    """ZTF history present but target not observable → NEEDS_MORE_DATA."""
    code, reason = _build_recommendation(
        ztf_history=[{
            "pre_existing": True,
            "new_activity": True,
            "classification": "SNIa",
        }],
        simbad=None,
        gw_coincidence=[],
        visibility={"observable": False},
        simbad_checked=True,
    )
    assert code == "NEEDS_MORE_DATA"
    assert reason


# ---------------------------------------------------------------------------
# _mjd_to_datetime
# ---------------------------------------------------------------------------

def test_mjd_to_datetime_gw170817():
    """
    GW170817 occurred at GPS 1187008882.4, corresponding to MJD ≈ 57982.5,
    which falls in August 2017.
    """
    dt = _mjd_to_datetime(57982.5)
    assert dt.year == 2017
    assert dt.month == 8


def test_likely_known_with_unknown_separation_does_not_crash():
    """A SIMBAD match with no computable separation (None) still explains itself."""
    code, reason = _build_recommendation(
        ztf_history=[{"pre_existing": True, "new_activity": False, "classification": "QSO"}],
        simbad={"name": "SDSS J123", "type": "QSO", "distance_arcsec": None},
        gw_coincidence=[],
        visibility={"observable": True},
        simbad_checked=True,
    )
    assert code == "LIKELY_KNOWN"
    assert "SDSS J123" in reason and "separation" not in reason


# ---------------------------------------------------------------------------
# GET /api/ilmt/followup
# ---------------------------------------------------------------------------

RA, DEC, MJD = 88.8, 7.4, 60000.0
UNAVAILABLE = "SIMBAD unavailable, not checked"
NOT_COMPARED = "happened in the previous 30 days; sky position not compared"


def _gw(superevent_id, **properties):
    return SimpleNamespace(
        superevent_id=superevent_id,
        event_time=_mjd_to_datetime(MJD) - timedelta(days=3),
        far=1e-9,
        classification={"BNS": 1.0},
        properties=properties,
    )


@pytest.fixture
def followup(monkeypatch):
    """Call the endpoint with the given GW rows and SIMBAD host behaviour
    (an exception to raise, a match dict, or None for "no match")."""

    async def call(gw_events=(), simbad=None):
        def host(self, *_args):
            if isinstance(simbad, Exception):
                raise simbad
            return simbad

        monkeypatch.setattr(EnrichmentService, "_query_simbad_host", host)
        monkeypatch.setattr(
            alerts_api, "_compute_visibility", lambda *a, **k: {"observable": True}
        )
        ztf = MagicMock()
        ztf.fetchall.return_value = []
        gw = MagicMock()
        gw.scalars.return_value.all.return_value = list(gw_events)
        session = MagicMock()
        session.execute = AsyncMock(side_effect=[ztf, gw])

        async def mock_db():
            yield session

        app.dependency_overrides[get_db] = mock_db
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get(
                    "/api/ilmt/followup", params={"ra": RA, "dec": DEC, "mjd": MJD}
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
        assert response.status_code == 200
        return response.json()

    return call


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "properties",
    [
        {},
        {"ra_center": None, "dec_center": None, "area_90_deg2": None},
        {"ra_center": RA, "dec_center": DEC, "area_90_deg2": None},
    ],
    ids=["no-keys", "null-position", "centre-without-area"],
)
async def test_unlocalized_gw_event_is_not_a_coincidence(followup, properties):
    without_gw = await followup()
    body = await followup([_gw("GW_UNLOCALIZED", **properties)])

    assert body["gw_coincidence"] == []
    assert [(e["superevent_id"], e["note"]) for e in body["gw_not_compared"]] == [
        ("GW_UNLOCALIZED", NOT_COMPARED)
    ]
    assert body["recommendation"] == without_gw["recommendation"] == "NEEDS_MORE_DATA"
    assert body["recommendation_reason"] == without_gw["recommendation_reason"]


@pytest.mark.asyncio
async def test_gw_event_localized_around_the_position_is_a_coincidence(followup):
    # 100 deg2 is a circle of radius 5.64 deg; the centre is 2 deg away.
    body = await followup([
        _gw("GW_INSIDE", ra_center=RA, dec_center=DEC + 2, area_90_deg2=100.0),
        _gw("GW_UNLOCALIZED"),
    ])

    [event] = body["gw_coincidence"]
    assert event["superevent_id"] == "GW_INSIDE"
    assert event["separation_deg"] == 2.0
    assert event["credible_radius_deg"] == 5.64
    assert body["recommendation"] == "PRIORITY_FOLLOWUP"
    assert "GW_INSIDE" in body["recommendation_reason"]
    assert "GW_UNLOCALIZED" not in body["recommendation_reason"]


@pytest.mark.asyncio
async def test_gw_event_localized_elsewhere_is_in_neither_list(followup):
    body = await followup([
        _gw("GW_OUTSIDE", ra_center=RA, dec_center=DEC + 20, area_90_deg2=100.0)
    ])

    assert body["gw_coincidence"] == []
    assert body["gw_not_compared"] == []  # it was compared
    assert body["recommendation"] == "NEEDS_MORE_DATA"


@pytest.mark.asyncio
async def test_simbad_no_match_is_reported_as_checked(followup):
    body = await followup(simbad=None)

    assert body["simbad"] is None
    assert body["simbad_status"] == "no_match"
    assert body["simbad_message"] is None
    assert "no SIMBAD counterpart" in body["recommendation_reason"]
    assert UNAVAILABLE not in body["recommendation_reason"]


@pytest.mark.asyncio
async def test_simbad_all_hosts_down_is_reported_as_not_checked(followup):
    body = await followup(simbad=SimbadUnavailable("down"))

    assert body["simbad"] is None
    assert body["simbad_status"] == "unavailable"
    assert body["simbad_message"] == UNAVAILABLE
    assert body["recommendation"] == "NEEDS_MORE_DATA"
    assert UNAVAILABLE in body["recommendation_reason"]
    assert "no SIMBAD counterpart" not in body["recommendation_reason"]
    assert "uncharacterised" not in body["recommendation_reason"]


@pytest.mark.asyncio
async def test_simbad_match_is_reported(followup):
    body = await followup(simbad={"name": "M31", "otype": "Galaxy", "distance_arcsec": 1.0})

    assert body["simbad"] == {"name": "M31", "type": "Galaxy", "distance_arcsec": 1.0}
    assert body["simbad_status"] == "match"
    assert body["simbad_message"] is None


@pytest.mark.parametrize(
    "ztf_history, gw_coincidence, code",
    [
        ([], [{"superevent_id": "GW1"}], "PRIORITY_FOLLOWUP"),
        ([{"pre_existing": True, "new_activity": True}], [], "PRIORITY_FOLLOWUP"),
        ([{"pre_existing": True, "new_activity": False}], [], "LIKELY_KNOWN"),
        ([], [], "NEEDS_MORE_DATA"),
    ],
)
def test_every_reason_says_when_simbad_was_not_checked(ztf_history, gw_coincidence, code):
    got, reason = _build_recommendation(
        ztf_history, None, gw_coincidence, {"observable": True}, simbad_checked=False
    )
    assert got == code
    assert reason.endswith(f"{UNAVAILABLE}.")
