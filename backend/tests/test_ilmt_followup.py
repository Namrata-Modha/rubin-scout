"""
Tests for the follow-up planner in app/api/alerts.py: GET /api/ilmt/followup.

No database and no network: the session is a mock and SIMBAD hosts are faked.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import alerts as alerts_api
from app.api.alerts import _mjd_to_datetime
from app.database import get_db
from app.enrichment.crossmatch import EnrichmentService, SimbadUnavailable
from app.main import app
from app.models.models import Object
from app.security import limiter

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


def _row(oid, broker_source, classification="SNIa", first=-10, last=10, **extra):
    """A stored object; first and last are days from the queried MJD."""
    row = SimpleNamespace(
        oid=oid, ra=RA, dec=DEC, classification=classification,
        classification_probability=0.9, n_detections=3, distance_arcsec=1.0,
        first_detection=_mjd_to_datetime(MJD + first),
        last_detection=_mjd_to_datetime(MJD + last),
        broker_source=broker_source,
        alert_url=None, sub_classification=None, classifier_name=None,
    )
    row.__dict__.update(extra)
    return row


@pytest.fixture
def followup(monkeypatch):
    """Call the endpoint with the given GW rows, SIMBAD host behaviour (an
    exception to raise, a match dict, or None for "no match") and stored objects.
    Extra keyword arguments are query parameters. call.session is the mock
    database session of the last call, call.observer what visibility was asked."""
    limiter.reset()  # this file makes more calls a minute than a visitor may

    async def call(gw_events=(), simbad=None, objects=(), status=200, **params):
        async def host(self, _host, _ra, _dec, radius):
            call.simbad_radius = radius
            if isinstance(simbad, Exception):
                raise simbad
            return simbad

        monkeypatch.setattr(EnrichmentService, "_query_simbad_host", host)
        def visibility(ra, dec, lat, lon, *_args):
            call.observer = (lat, lon)
            return {"observable": True}

        monkeypatch.setattr(alerts_api, "_compute_visibility", visibility)
        stored = MagicMock()
        stored.fetchall.return_value = list(objects)
        gw = MagicMock()
        gw.scalars.return_value.all.return_value = list(gw_events)
        session = MagicMock()
        session.execute = AsyncMock(side_effect=[stored, gw])
        call.session = session

        async def mock_db():
            yield session

        app.dependency_overrides[get_db] = mock_db
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get(
                    "/api/ilmt/followup", params={"ra": RA, "dec": DEC, "mjd": MJD, **params}
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
        assert response.status_code == status
        return response.json()

    return call


@pytest.mark.asyncio
async def test_no_verdict_is_returned(followup):
    body = await followup()

    assert set(body) == {
        "query", "database_matches", "database_matches_truncated", "simbad", "simbad_status",
        "simbad_message", "simbad_host", "simbad_radius_arcsec", "iau_star",
        "gw_coincidence", "gw_not_compared", "visibility",
    }  # in particular no recommendation and no recommendation_reason


# --- Objects in our own database ---


@pytest.mark.asyncio
async def test_chime_frb_rows_are_excluded_before_the_limit(followup):
    """In the SQL, so that bursts cannot use up the 50 places."""
    await followup()

    sql = str(followup.session.execute.await_args_list[0].args[0])
    assert "LOWER(COALESCE(broker_source, '')) <> 'chimefrb'" in sql
    assert sql.index("chimefrb") < sql.index("LIMIT")


@pytest.mark.asyncio
@pytest.mark.parametrize("stored, truncated", [(50, False), (51, True)])
async def test_more_than_50_matches_are_cut_and_said_to_be(followup, stored, truncated):
    body = await followup(objects=[_row(f"ZTF{i}", "alerce") for i in range(stored)])

    assert followup.session.execute.await_args_list[0].args[1]["row_limit"] == 51
    assert [m["oid"] for m in body["database_matches"]] == [f"ZTF{i}" for i in range(50)]
    assert body["database_matches_truncated"] is truncated


@pytest.mark.asyncio
async def test_tns_rows_say_whether_tns_gives_a_type(followup):
    body = await followup(objects=[
        _row("typed", "tns", sub_classification="SN Ia", classifier_name="spectroscopic"),
        _row("untyped", "tns", classification=None),
        # A TNS type that is not in our own class list
        _row("other-type", "tns", classification=None, sub_classification="Galaxy"),
        # scripts/ingest_tns_cron.py puts ALeRCE's class in the same column
        _row("alerce-guess", "tns", classification=None, sub_classification="QSO",
             classifier_name="lc_classifier"),
        _row("not-tns", "alerce"),
    ])

    assert {m["oid"]: m["tns_classified"] for m in body["database_matches"]} == {
        "typed": True, "untyped": False, "other-type": True, "alerce-guess": False,
        "not-tns": None,
    }


def test_the_object_page_gets_the_same_tns_status():
    assert Object(oid="A", broker_source="tns").to_dict()["tns_classified"] is False
    assert Object(
        oid="B", broker_source="tns", classification="SNIa"
    ).to_dict()["tns_classified"] is True


@pytest.mark.asyncio
async def test_only_alerce_rows_link_to_alerce(followup):
    body = await followup(objects=[
        _row("AT2026frd", "tns"),
        _row("ZTF26aavkpsy", "alerce"),
        _row("ZTF26bbbbbbb", "ALeRCE"),  # spelling used by ingest_alerce_cron.py
        _row("ZTF26ccccccc", None),
    ])

    assert [(m["oid"], m["broker_source"], m["alerce_url"]) for m in body["database_matches"]] == [
        ("AT2026frd", "tns", None),
        ("ZTF26aavkpsy", "alerce", "https://alerce.online/object/ZTF26aavkpsy"),
        ("ZTF26bbbbbbb", "ALeRCE", "https://alerce.online/object/ZTF26bbbbbbb"),
        ("ZTF26ccccccc", None, None),
    ]


# --- Observatory ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"observatory_key": "atlantis"},
        {"observatory_key": "custom"},
        {"observatory_key": "custom", "obs_lat": 10.0},
        {"observatory_key": "custom", "obs_lon": 10.0},
    ],
    ids=["unknown", "custom-no-coordinates", "custom-no-lon", "custom-no-lat"],
)
async def test_unusable_observatory_is_rejected(followup, params):
    body = await followup(status=422, **params)

    assert "observatory_key" in body["detail"]
    followup.session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params, name, observer",
    [
        ({}, "Devasthal (ARIES/ILMT)", (29.3617, 79.6862)),
        ({"observatory_key": "paranal"}, "Paranal (VLT)", (-24.6275, -70.4044)),
        (
            {"observatory_key": "custom", "obs_lat": 0.0, "obs_lon": 0.0},
            "Custom location", (0.0, 0.0),
        ),
    ],
    ids=["default", "preset", "custom-at-zero"],
)
async def test_visibility_is_for_the_selected_observatory(followup, params, name, observer):
    body = await followup(**params)

    assert body["visibility"]["observatory_name"] == name
    assert followup.observer == observer


# --- Gravitational waves ---


@pytest.mark.asyncio
async def test_retired_gw_events_are_excluded(followup):
    await followup()

    gw_query = followup.session.execute.await_args_list[1].args[0]
    assert "gw_events.retired_at IS NULL" in str(gw_query.whereclause)


@pytest.mark.asyncio
async def test_gw_events_are_newest_first(followup):
    await followup()

    gw_query = followup.session.execute.await_args_list[1].args[0]
    assert str(gw_query).endswith("ORDER BY gw_events.event_time DESC")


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
    body = await followup([_gw("GW_UNLOCALIZED", **properties)])

    assert body["gw_coincidence"] == []
    assert [(e["superevent_id"], e["note"]) for e in body["gw_not_compared"]] == [
        ("GW_UNLOCALIZED", NOT_COMPARED)
    ]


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
    assert [e["superevent_id"] for e in body["gw_not_compared"]] == ["GW_UNLOCALIZED"]


@pytest.mark.asyncio
async def test_gw_event_localized_elsewhere_is_in_neither_list(followup):
    body = await followup([
        _gw("GW_OUTSIDE", ra_center=RA, dec_center=DEC + 20, area_90_deg2=100.0)
    ])

    assert body["gw_coincidence"] == []
    assert body["gw_not_compared"] == []  # it was compared


@pytest.mark.asyncio
async def test_simbad_no_match_is_reported_as_checked(followup):
    body = await followup(simbad=None)

    assert body["simbad"] is None
    assert body["simbad_status"] == "no_match"
    assert body["simbad_message"] is None


@pytest.mark.asyncio
async def test_simbad_all_hosts_down_is_reported_as_not_checked(followup):
    body = await followup(simbad=SimbadUnavailable("down"))

    assert body["simbad"] is None
    assert body["simbad_status"] == "unavailable"
    assert body["simbad_message"] == UNAVAILABLE


@pytest.mark.asyncio
async def test_simbad_match_is_reported(followup):
    body = await followup(simbad={"name": "M31", "otype": "G", "distance_arcsec": 1.0})

    assert body["simbad"] == {
        "name": "M31", "type": "G", "type_description": "Galaxy", "distance_arcsec": 1.0,
    }
    assert body["simbad_status"] == "match"
    assert body["simbad_message"] is None


@pytest.mark.asyncio
async def test_simbad_type_is_the_raw_code_with_a_separate_description(followup):
    match = {"name": "* alf Ori", "otype": "s*r", "distance_arcsec": 0.14}
    simbad = (await followup(simbad=match))["simbad"]
    assert (simbad["type"], simbad["type_description"]) == ("s*r", "Red Supergiant")

    simbad = (await followup(simbad={**match, "otype": "new"}))["simbad"]
    assert (simbad["type"], simbad["type_description"]) == ("new", None)


# --- IAU star names ---


@pytest.mark.asyncio
async def test_betelgeuse_is_named_while_simbad_stays_not_checked(followup):
    body = await followup(simbad=SimbadUnavailable("down"), ra=88.79299, dec=7.40706)

    assert body["iau_star"] == {
        "name": "Betelgeuse", "designation": "HR 2061", "distance_arcsec": 0.18,
    }
    assert body["simbad"] is None
    assert body["simbad_status"] == "unavailable"
    assert body["simbad_message"] == UNAVAILABLE


@pytest.mark.asyncio
async def test_no_star_is_named_when_none_is_near(followup):
    assert (await followup())["iau_star"] is None


@pytest.mark.asyncio
async def test_star_names_use_the_simbad_search_radius(followup):
    """The radius is raised to 10 arcsec, so a star 9 arcsec away is found."""
    position = {"ra": 88.792939, "dec": 7.407064 + 9 / 3600}

    assert (await followup(radius_arcsec=5, **position))["iau_star"]["name"] == "Betelgeuse"
    position["dec"] += 3 / 3600  # 12 arcsec away
    assert (await followup(radius_arcsec=5, **position))["iau_star"] is None
    assert (await followup(radius_arcsec=15, **position))["iau_star"]["name"] == "Betelgeuse"


# --- SIMBAD, continued ---


@pytest.mark.asyncio
async def test_simbad_match_with_unknown_separation(followup):
    """SIMBAD can return a match with no usable position."""
    body = await followup(simbad={"name": "M31", "otype": "Galaxy", "distance_arcsec": None})

    assert body["simbad"]["distance_arcsec"] is None
    assert body["simbad_status"] == "match"


@pytest.mark.asyncio
@pytest.mark.parametrize("asked, searched", [(2.0, 10.0), (30.0, 30.0)])
@pytest.mark.parametrize("match", [None, {"name": "M31", "otype": None, "distance_arcsec": 1.0}])
async def test_the_simbad_radius_and_host_are_reported(followup, asked, searched, match):
    body = await followup(simbad=match, radius_arcsec=asked)

    assert followup.simbad_radius == searched
    assert body["simbad_radius_arcsec"] == searched
    assert body["simbad_host"] == "simbad.cds.unistra.fr"
    if match:
        assert body["simbad"]["type"] is None
