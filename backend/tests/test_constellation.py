"""Constellation names, worked out on the server from RA/Dec.

Covers the helper (app/utils/constellations.py) and every endpoint whose rows
carry a position: each returns a ``constellation`` field. No database and no
network: sessions are mocks and astropy reads a table that ships with it.
"""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord, get_constellation
from httpx import ASGITransport, AsyncClient

from app.database import get_db
from app.main import app
from app.models.models import Object
from app.utils.constellations import add_constellation, constellation_of


@pytest.fixture
def anyio_backend():
    return "asyncio"


# The 88 IAU constellations, as astropy spells them.
IAU_88 = {
    "Andromeda", "Antlia", "Apus", "Aquarius", "Aquila", "Ara", "Aries", "Auriga",
    "Boötes", "Caelum", "Camelopardalis", "Cancer", "Canes Venatici", "Canis Major",
    "Canis Minor", "Capricornus", "Carina", "Cassiopeia", "Centaurus", "Cepheus",
    "Cetus", "Chamaeleon", "Circinus", "Columba", "Coma Berenices", "Corona Australis",
    "Corona Borealis", "Corvus", "Crater", "Crux", "Cygnus", "Delphinus", "Dorado",
    "Draco", "Equuleus", "Eridanus", "Fornax", "Gemini", "Grus", "Hercules",
    "Horologium", "Hydra", "Hydrus", "Indus", "Lacerta", "Leo", "Leo Minor", "Lepus",
    "Libra", "Lupus", "Lynx", "Lyra", "Mensa", "Microscopium", "Monoceros", "Musca",
    "Norma", "Octans", "Ophiuchus", "Orion", "Pavo", "Pegasus", "Perseus", "Phoenix",
    "Pictor", "Pisces", "Piscis Austrinus", "Puppis", "Pyxis", "Reticulum", "Sagitta",
    "Sagittarius", "Scorpius", "Sculptor", "Scutum", "Serpens", "Sextans", "Taurus",
    "Telescopium", "Triangulum", "Triangulum Australe", "Tucana", "Ursa Major",
    "Ursa Minor", "Vela", "Virgo", "Volans", "Vulpecula",
}


def test_the_reference_list_has_88_names():
    assert len(IAU_88) == 88


# ── The helper ────────────────────────────────────────────────────────────────

FOUR_POSITIONS = [(88.7929, 7.4071), (37.9546, 89.2641), (101.2872, -16.7161), (54.85, -27.52)]


@pytest.mark.parametrize("ra, dec", FOUR_POSITIONS)
def test_the_four_positions_return_what_astropy_returns(ra, dec):
    expected = str(get_constellation(SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs")))
    assert constellation_of(ra, dec) == expected


def test_known_positions_have_their_known_names():
    assert constellation_of(88.7929, 7.4071) == "Orion"            # Betelgeuse
    assert constellation_of(37.9546, 89.2641) == "Ursa Minor"      # Polaris
    assert constellation_of(101.2872, -16.7161) == "Canis Major"   # Sirius


def test_the_south_celestial_pole_is_octans():
    assert constellation_of(10.0, -89.9) == "Octans"
    assert constellation_of(200.0, -89.9) == "Octans"   # any RA at the pole


def test_ra_wraps_sensibly_across_zero():
    assert constellation_of(359.99, 10.0) == constellation_of(0.01, 10.0) == "Pisces"
    assert constellation_of(360.0, 10.0) == constellation_of(0.0, 10.0)   # 360 is 0


@pytest.mark.parametrize(
    "ra, dec",
    [
        (None, 10.0), (10.0, None), (None, None),
        (float("nan"), 10.0), (10.0, float("nan")),
        (float("inf"), 10.0), (10.0, float("-inf")),
        ("abc", 10.0), (10.0, "north"), ("12.5", "10"),
        (10.0, 91.0), (10.0, -91.0),
        (-0.5, 10.0), (360.5, 10.0),
        (True, 10.0), (10**400, 10.0),
    ],
)
def test_unusable_positions_give_none_not_a_guess(ra, dec):
    assert constellation_of(ra, dec) is None


def test_the_edges_of_the_valid_range_are_usable():
    assert constellation_of(0.0, 90.0) == "Ursa Minor"
    assert constellation_of(360.0, -90.0) == "Octans"


def test_a_list_keeps_order_and_length_and_marks_bad_entries_none():
    ras = [88.7929, None, 101.2872, 10.0, float("nan"), 37.9546]
    decs = [7.4071, 10.0, -16.7161, 91.0, 5.0, 89.2641]
    assert constellation_of(ras, decs) == [
        "Orion", None, "Canis Major", None, None, "Ursa Minor",
    ]


def test_empty_and_all_bad_lists():
    assert constellation_of([], []) == []
    assert constellation_of([None, "x"], [1.0, 2.0]) == [None, None]


def test_numpy_input_is_accepted():
    names = constellation_of(np.array([88.7929, 37.9546]), np.array([7.4071, 89.2641]))
    assert names == ["Orion", "Ursa Minor"]
    assert constellation_of(np.float32(88.79), np.float32(7.41)) == "Orion"


def test_mismatched_lists_are_an_error_not_a_silent_truncation():
    with pytest.raises(ValueError):
        constellation_of([1.0, 2.0], [1.0])
    with pytest.raises(ValueError):
        constellation_of([1.0, 2.0], 1.0)


def test_a_whole_sky_grid_only_ever_gets_official_names():
    ra = np.arange(0.0, 360.0 + 1e-9, 2.0)
    dec = np.arange(-90.0, 90.0 + 1e-9, 2.0)
    grid_ra, grid_dec = np.meshgrid(ra, dec)
    names = constellation_of(list(grid_ra.ravel()), list(grid_dec.ravel()))

    assert len(names) == ra.size * dec.size
    assert None not in names
    assert set(names) <= IAU_88
    assert "deep space" not in " ".join(names).lower()
    assert len(set(names)) > 80          # nearly every constellation is hit at 2 degrees


def test_500_positions_are_fast():
    rng = np.random.default_rng(0)
    ra = list(rng.uniform(0, 360, 500))
    dec = list(np.degrees(np.arcsin(rng.uniform(-1, 1, 500))))
    constellation_of(ra[:2], dec[:2])    # warm-up: loads the boundary table
    start = time.perf_counter()
    constellation_of(ra, dec)
    assert time.perf_counter() - start < 1.0


def test_add_constellation_adds_only_its_own_key():
    rows = [{"oid": "a", "ra": 88.7929, "dec": 7.4071}, {"oid": "b", "ra": None, "dec": None}]
    out = add_constellation(rows)
    assert out is rows
    assert rows == [
        {"oid": "a", "ra": 88.7929, "dec": 7.4071, "constellation": "Orion"},
        {"oid": "b", "ra": None, "dec": None, "constellation": None},
    ]
    assert add_constellation([]) == []


def test_astropys_odd_spellings_become_the_official_ones(monkeypatch):
    from app.utils import constellations

    odd = np.array(["Ophiucus", "Chamaleon", "Pisces Austrinus", "Crux ", "Boötes", "Orion"])
    monkeypatch.setattr(constellations, "get_constellation", lambda _coords: odd)

    names = constellation_of([1.0] * 6, [1.0] * 6)

    assert names == ["Ophiuchus", "Chamaeleon", "Piscis Austrinus", "Crux", "Boötes", "Orion"]
    assert set(names) <= IAU_88


def test_a_failing_astropy_gives_none_not_an_error(monkeypatch):
    from app.utils import constellations

    def boom(_coords):
        raise RuntimeError("table unreadable")

    monkeypatch.setattr(constellations, "get_constellation", boom)
    assert constellation_of([88.7929, 37.9546], [7.4071, 89.2641]) == [None, None]


# ── The docs say the same plain thing everywhere ──────────────────────────────

def test_the_docs_describe_the_constellation_one_way_and_drop_the_old_wording():
    from pathlib import Path

    docs = Path(__file__).resolve().parents[2] / "docs"
    texts = {name: (docs / name).read_text(encoding="utf-8")
             for name in ("science-guide.md", "architecture.md")}
    statement = "88 official IAU constellation boundaries (via astropy)"
    border = "can fall in the neighbouring constellation"

    assert texts["science-guide.md"].count(statement) == 4
    assert texts["architecture.md"].count(statement) == 1
    for name, text in texts.items():
        assert text.count(border) == text.count(statement), name
        assert "deep space" not in text.lower(), name
        assert "rough constellation" not in text.lower(), name
        assert "constellation label is" not in text.lower(), name


# ── Every endpoint whose rows carry a position returns the field ──────────────

ORION = (88.7929, 7.4071)


async def _call(session, method, path, **kwargs):
    async def _mock_db():
        yield session

    app.dependency_overrides[get_db] = _mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await getattr(client, method)(path, **kwargs)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _object(oid="ZTF26aavkpsy", ra=ORION[0], dec=ORION[1]):
    return Object(oid=oid, ra=ra, dec=dec, n_detections=3)


@pytest.mark.anyio
async def test_recent_alerts_rows_have_a_constellation():
    count = MagicMock()
    count.scalar.return_value = 2
    rows = MagicMock()
    rows.scalars.return_value.all.return_value = [_object(), _object("ZTF26aaaaaaa", 37.9546, 89.2641)]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count, rows])

    response = await _call(session, "get", "/api/alerts/recent")

    assert response.status_code == 200
    alerts = response.json()["alerts"]
    assert [a["constellation"] for a in alerts] == ["Orion", "Ursa Minor"]
    assert alerts[0]["oid"] == "ZTF26aavkpsy" and alerts[0]["ra"] == ORION[0]   # old fields intact


@pytest.mark.anyio
async def test_alert_detail_object_has_a_constellation():
    found = MagicMock()
    found.scalar_one_or_none.return_value = _object()
    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[found, empty, empty])

    response = await _call(session, "get", "/api/alerts/ZTF26aavkpsy")

    assert response.status_code == 200
    assert response.json()["object"]["constellation"] == "Orion"
    assert response.json()["object"]["classification_probability"] is None   # old field intact


@pytest.mark.anyio
async def test_cone_search_results_have_a_constellation():
    row = SimpleNamespace(
        oid="ZTF26aavkpsy", ra=ORION[0], dec=ORION[1], classification="SNIa",
        classification_probability=0.9, last_detection=None, distance_arcsec=1.5,
        cross_match_name=None, broker_source="alerce",
    )
    result = MagicMock()
    result.fetchall.return_value = [row]
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    response = await _call(
        session, "get", "/api/alerts/conesearch/query", params={"ra": 88.8, "dec": 7.4}
    )

    assert response.status_code == 200
    assert response.json()["results"][0]["constellation"] == "Orion"
    assert response.json()["results"][0]["cross_match"] is None


@pytest.mark.anyio
async def test_ilmt_followup_database_matches_have_a_constellation(monkeypatch):
    from app.api import alerts as alerts_api

    monkeypatch.setattr(alerts_api, "_compute_visibility", lambda *a, **k: {"observable": True})
    monkeypatch.setattr(
        alerts_api.EnrichmentService, "_query_simbad",
        AsyncMock(return_value=alerts_api.SimbadAnswer(None, "simbad.harvard.edu")),
    )
    row = SimpleNamespace(
        oid="ZTF26aavkpsy", ra=ORION[0], dec=ORION[1], classification="SNIa",
        classification_probability=0.9, first_detection=None, last_detection=None,
        n_detections=3, broker_source="alerce", distance_arcsec=1.0,
        sub_classification=None, classifier_name=None,
    )
    stored = MagicMock()
    stored.fetchall.return_value = [row]
    gw = MagicMock()
    gw.scalars.return_value.all.return_value = []
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[stored, gw])

    response = await _call(
        session, "get", "/api/ilmt/followup", params={"ra": 88.8, "dec": 7.4, "mjd": 60000}
    )

    assert response.status_code == 200
    assert response.json()["database_matches"][0]["constellation"] == "Orion"


def _live_row(ra=266.695, dec=-24.062, payload=None):
    row = MagicMock()
    row.id = 1
    row.external_id = "3444419073915015052"
    row.ra, row.dec = ra, dec
    row.alert_type = "ztf_fink"
    row.classification = "SN candidate"
    row.classification_score = 0.48
    row.jd = 2461198.919
    row.detected_at = None
    row.ingested_at = None
    row.oid = None
    row.raw_payload = payload if payload is not None else {}
    return row


@pytest.mark.anyio
async def test_live_alerts_rows_have_a_constellation_or_none():
    count = MagicMock()
    count.scalar_one.return_value = 2
    rows = MagicMock()
    rows.scalars.return_value.all.return_value = [_live_row(), _live_row(ra=None, dec=None)]
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count, rows])

    response = await _call(session, "get", "/api/alerts/live")

    assert response.status_code == 200
    alerts = response.json()["alerts"]
    assert [a["constellation"] for a in alerts] == ["Sagittarius", None]
    assert alerts[0]["classification_score"] == 0.48          # old field intact


@pytest.mark.anyio
async def test_live_alert_detail_has_a_constellation_and_ignores_the_alerts_own():
    # Fink's payload says "Orion"; the position says Sagittarius. The server decides.
    payload = {"i:ra": 266.69, "i:dec": -24.06, "v:constellation": "Orion"}
    result = MagicMock()
    result.scalar_one_or_none.return_value = _live_row(payload=payload)
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    response = await _call(session, "get", "/api/live-alerts/live/3444419073915015052")

    assert response.status_code == 200
    data = response.json()
    assert data["constellation"] == "Sagittarius"
    assert data["context"]["constellation"] == "Orion"        # old field untouched


@pytest.mark.anyio
async def test_live_alert_detail_falls_back_to_the_payload_position():
    result = MagicMock()
    result.scalar_one_or_none.return_value = _live_row(
        ra=None, dec=None, payload={"i:ra": 266.69, "i:dec": -24.06}
    )
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    response = await _call(session, "get", "/api/live-alerts/live/3444419073915015052")

    assert response.json()["constellation"] == "Sagittarius"


@pytest.mark.anyio
async def test_live_alert_detail_with_no_position_has_a_null_constellation():
    result = MagicMock()
    result.scalar_one_or_none.return_value = _live_row(ra=None, dec=None, payload={})
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    response = await _call(session, "get", "/api/live-alerts/live/3444419073915015052")

    assert response.status_code == 200
    assert response.json()["constellation"] is None


CANDIDATE = {"oid": "ZTF26aavkpsy", "ra": ORION[0], "dec": ORION[1], "classification": "SNIa"}


@pytest.mark.anyio
async def test_gw_stored_candidates_have_a_constellation(monkeypatch):
    from app.api import gw

    monkeypatch.setattr(
        gw.gw_service, "get_stored_candidates", AsyncMock(return_value=[dict(CANDIDATE)])
    )
    response = await _call(MagicMock(), "get", "/api/gw/events/S190425z/candidates")

    assert response.status_code == 200
    assert response.json()["candidates"][0]["constellation"] == "Orion"


@pytest.mark.anyio
async def test_gw_crossmatch_candidates_have_a_constellation(monkeypatch):
    from app.api import gw

    monkeypatch.setattr(
        gw.gw_service, "cross_match_event", AsyncMock(return_value=[dict(CANDIDATE)])
    )
    response = await _call(MagicMock(), "post", "/api/gw/events/S190425z/crossmatch")

    assert response.status_code == 200
    assert response.json()["candidates"][0]["constellation"] == "Orion"
