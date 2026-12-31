"""Rubin images, star field and brightness history, fetched on demand.

Real Fink answers come from rubin_lookup_samples.py. Everything built by
``mock_row`` or served by ``httpx_mock`` with other content is a MOCK. No test
calls the network: pytest-httpx refuses any request that has no mocked answer.
"""

import json
import logging
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.api import alerts_live
from app.database import get_db
from app.enrichment import rubin_lookups
from app.enrichment.rubin_lookups import build_history, observing_night
from app.main import app
from app.security import limiter
from tests.rubin_lookup_samples import (
    AFMB_ALL,
    AFMB_ON_2026_12_29,
    AKXW_ALL,
    DIFFERENCE_PNG,
    STRONG_NIGHT_ALL,
    TEMPLATE_CHANGE_Z,
    UNCLEAR_ALL,
    VTM_ALL,
)

ALERT = "171405084085715059"
OBJECT = "171141216510410769"
BASE = f"/api/live-alerts/live/{ALERT}"
MOCK_JPEG = b"\xff\xd8\xff\xe0 MOCK, not a real picture"

IMAGE_ROUTES = [f"{BASE}/images/science", f"{BASE}/images/template",
                f"{BASE}/images/difference", f"{BASE}/sky"]
ALL_ROUTES = [*IMAGE_ROUTES, f"{BASE}/history"]


# ── Pure calculations ─────────────────────────────────────────────────────────

def mock_row(mjd=61360.1, band="r", flux=10000.0, err=100.0, template=(0, 1.0, 2.0, 3.0), id_=1):
    """A MOCK detection in the shape Fink sends."""
    version, low, mean, high = template
    return {
        "r:diaSourceId": id_, "r:midpointMjdTai": mjd, "r:band": band,
        "r:psfFlux": flux, "r:psfFluxErr": err, "r:templateVersion": version,
        "r:templateMjdMin": low, "r:templateMjdMean": mean, "r:templateMjdMax": high,
    }


def trends(history):
    return {t["band"]: (t["direction"], t["percent_change"]) for t in history["trends"]}


def test_real_object_gives_29_comparable_of_38_and_fades_in_every_band():
    history = build_history(AFMB_ON_2026_12_29)
    assert history["total_sightings"] == 38
    assert len(history["points"]) == 29
    assert history["not_comparable"] == 9
    assert history["unusable"] == 0
    assert trends(history) == {
        "r": ("fading", pytest.approx(-34.5, abs=0.1)),
        "i": ("fading", pytest.approx(-29.7, abs=0.1)),
        "z": ("fading", pytest.approx(-33.6, abs=0.1)),
    }


def test_counts_always_add_up():
    for rows in (AFMB_ALL, AFMB_ON_2026_12_29, TEMPLATE_CHANGE_Z):
        h = build_history(rows)
        assert len(h["points"]) + h["not_comparable"] + h["unusable"] == h["total_sightings"]


def test_a_change_of_comparison_photo_is_not_reported_as_a_change_in_brightness():
    fluxes = [row["r:psfFlux"] for row in TEMPLATE_CHANGE_Z]
    assert max(fluxes) > 45000 and min(fluxes) < -22000      # the jump is in the input

    history = build_history(TEMPLATE_CHANGE_Z)
    assert history["points"]
    assert all(point["flux_ujy"] < 0 for point in history["points"])
    assert trends(history) == {"z": ("steady", None)}


def test_two_recorded_comparison_photos_are_not_mixed():
    old, new = (0, 1.0, 2.0, 3.0), (1, 1.0, 2.0, 3.0)
    history = build_history([
        mock_row(61360.1, flux=45000.0, template=old), mock_row(61370.1, flux=-22000.0, template=new),
    ])
    assert [p["flux_ujy"] for p in history["points"]] == [-22.0]
    assert (history["not_comparable"], history["trends"]) == (1, [])


@pytest.mark.parametrize("position", range(4))
def test_each_template_detail_must_match(position):
    other = [0, 1.0, 2.0, 3.0]
    other[position] = 9
    history = build_history([mock_row(61360.1, template=other), mock_row(61370.1)])
    assert (len(history["points"]), history["not_comparable"]) == (1, 1)


def test_null_template_on_the_newest_detection_leaves_the_band_empty():
    nothing = (None, None, None, None)
    history = build_history([mock_row(61360.1), mock_row(61370.1, template=nothing),
                             mock_row(61365.1, band="i")])
    assert [p["band"] for p in history["points"]] == ["i"]
    assert history["not_comparable"] == 2


def test_version_zero_is_a_real_version_and_one_missing_detail_is_enough_to_leave_out():
    assert len(build_history([mock_row()])["points"]) == 1
    assert build_history([mock_row(template=(0, 1.0, None, 3.0))])["not_comparable"] == 1


def test_bands_moving_in_opposite_directions_are_both_reported():
    history = build_history([
        mock_row(61360.1, "z", 10000.0), mock_row(61370.1, "z", 20000.0),
        mock_row(61360.1, "g", 10000.0), mock_row(61370.1, "g", 5000.0),
    ])
    assert trends(history) == {"g": ("fading", -50.0), "z": ("brightening", 100.0)}
    assert [t["band"] for t in history["trends"]] == ["g", "z"]     # blue to infrared


@pytest.mark.parametrize("last,err,direction", [
    (12000.0, 100.0, "brightening"),
    (8000.0, 100.0, "fading"),
    (10900.0, 100.0, "steady"),     # certain, but only 9%
    (13000.0, 1000.0, "steady"),    # 30%, but only 2.1 times the combined error
])
def test_a_trend_needs_both_certainty_and_size(last, err, direction):
    history = build_history([mock_row(61360.1, err=err), mock_row(61370.1, flux=last, err=err)])
    assert history["trends"][0]["direction"] == direction


@pytest.mark.parametrize("first,last,direction", [
    (-10000.0, -20000.0, "fading"),
    (-20000.0, -10000.0, "brightening"),
    (-10000.0, 10000.0, "brightening"),
])
def test_negative_flux_has_a_direction_but_no_percentage(first, last, direction):
    history = build_history([mock_row(61360.1, flux=first), mock_row(61370.1, flux=last)])
    assert trends(history) == {"r": (direction, None)}


def test_real_object_that_turned_in_one_band_is_not_called_brightening_there():
    found = {t["band"]: t for t in build_history(AKXW_ALL)["trends"]}
    assert {band: t["direction"] for band, t in found.items()} == {
        "g": "peaked", "r": "brightening", "i": "brightening", "z": "brightening",
    }
    assert found["g"]["turn_night"] == "2026-12-14"
    assert found["g"]["turn_flux_ujy"] == pytest.approx(169.2879, abs=0.001)
    assert found["g"]["percent_change"] is None
    assert "turn_night" not in found["r"]


def test_real_object_with_one_weak_bump_is_still_fading():
    found = {t["band"]: t for t in build_history(VTM_ALL)["trends"]}
    assert {band: t["direction"] for band, t in found.items()} == {
        "r": "fading", "i": "fading", "z": "fading",
    }
    assert all("turn_night" not in t for t in found.values())


def test_real_object_whose_peak_is_confirmed_by_one_strong_night():
    found = {t["band"]: t for t in build_history(STRONG_NIGHT_ALL)["trends"]}
    assert (found["r"]["direction"], found["r"]["turn_night"]) == ("peaked", "2026-12-07")
    # r alone is enough: the peak in i is a week later, too far away to confirm it.
    only_r = [row for row in STRONG_NIGHT_ALL if row["r:band"] == "r"]
    assert trends(build_history(only_r)) == {"r": ("peaked", None)}
    assert found["i"]["turn_night"] == "2026-12-14"


def test_real_object_with_one_doubtful_night_is_unclear():
    assert trends(build_history(UNCLEAR_ALL)) == {
        "i": ("unclear", None), "z": ("steady", pytest.approx(-41.1, abs=0.1)),
    }


def nightly(*fluxes, err=100.0):
    """The one trend of a MOCK object seen once a night, a night apart."""
    rows = [mock_row(61360.1 + n, flux=flux, err=err) for n, flux in enumerate(fluxes)]
    return build_history(rows)["trends"][0]


@pytest.mark.parametrize("fluxes,direction,turn_night,turn_flux", [
    ((10e3, 20e3, 14e3), "peaked", "2026-11-16", 20.0),
    ((10e3, 20e3, 5e3), "peaked", "2026-11-16", 20.0),       # fainter in the end
    ((10e3, 15e3, 20e3, 10e3), "peaked", "2026-11-17", 20.0),  # first and last are equal
    ((20e3, 10e3, 15e3), "dipped", "2026-11-16", 10.0),
    ((20e3, 10e3, 25e3), "dipped", "2026-11-16", 10.0),      # brighter in the end
    ((-30e3, -10e3, -20e3), "peaked", "2026-11-16", -10.0),  # higher is always brighter
    ((-10e3, -30e3, -20e3), "dipped", "2026-11-16", -30.0),
    ((-5e3, 5e3, -5e3), "peaked", "2026-11-16", 5.0),
])
def test_a_turn_is_reported_with_its_night_and_no_percentage(
    fluxes, direction, turn_night, turn_flux
):
    trend = nightly(*fluxes)
    assert (trend["direction"], trend["turn_night"], trend["turn_flux_ujy"]) == (
        direction, turn_night, turn_flux
    )
    assert trend["percent_change"] is None


def test_a_peak_and_a_dip_together_are_varied():
    trend = nightly(10e3, 20e3, 5e3, 10e3)
    assert (trend["direction"], trend["percent_change"]) == ("varied", None)
    assert "turn_night" not in trend


@pytest.mark.parametrize("fluxes,err,direction", [
    ((10e3, 20e3, 18.5e3), 100.0, "brightening"),   # the fall is certain, but only 7.5%
    ((10e3, 10.9e3, 5e3), 100.0, "fading"),         # the rise is certain, but only 9%
    ((10e3, 13e3, 10e3), 1000.0, "steady"),         # 30%, but only 2.1 times the error
    ((10e3, 20e3), 100.0, "brightening"),           # two nights can never be a turn
    ((20e3, 10e3), 100.0, "fading"),
    ((10e3, 10e3), 100.0, "steady"),
])
def test_what_is_not_a_turn(fluxes, err, direction):
    trend = nightly(*fluxes, err=err)
    assert trend["direction"] == direction
    assert trend["percent_change"] is not None
    assert "turn_night" not in trend


def two_bands(g, r, r_starts=0):
    """Directions of a MOCK object in two bands, each seen once a night."""
    rows = [mock_row(61360.1 + n, "g", f) for n, f in enumerate(g)]
    rows += [mock_row(61360.1 + r_starts + n, "r", f) for n, f in enumerate(r)]
    return [t["direction"] for t in build_history(rows)["trends"]]


# Up 15% and down 13%: a candidate, but weak.
WEAK_PEAK, WEAK_DIP = (10e3, 11.5e3, 10e3), (10e3, 8.5e3, 10e3)


def test_a_turn_confirmed_only_by_two_candidate_nights():
    assert nightly(*WEAK_PEAK)["direction"] == "unclear"
    trend = nightly(10e3, 11.5e3, 11.6e3, 10e3)
    assert (trend["direction"], trend["turn_night"]) == ("peaked", "2026-11-17")
    assert nightly(10e3, 8.5e3, 8.4e3, 10e3)["direction"] == "dipped"


@pytest.mark.parametrize("fluxes,err,direction", [
    ((10e3, 20e3, 10e3), 100.0, "peaked"),
    ((10e3, 5e3, 10e3), 100.0, "dipped"),
    ((10e3, 12.4e3, 9e3), 100.0, "unclear"),    # the rise is only 24%
    ((10e3, 14e3, 10.6e3), 100.0, "unclear"),   # the fall is only 24%
    ((10e3, 14e3, 10e3), 600.0, "unclear"),     # 40%, but only 4.7 times the error
])
def test_a_turn_confirmed_only_by_one_strong_night(fluxes, err, direction):
    assert nightly(*fluxes, err=err)["direction"] == direction


@pytest.mark.parametrize("nights_apart,expected", [
    (0, ["peaked", "peaked"]), (3, ["peaked", "peaked"]), (4, ["unclear", "unclear"]),
])
def test_a_turn_confirmed_only_by_another_band(nights_apart, expected):
    assert two_bands(WEAK_PEAK, WEAK_PEAK, nights_apart) == expected
    # The order of the bands in time does not matter.
    assert two_bands(WEAK_PEAK, WEAK_PEAK, -nights_apart) == expected


def test_only_the_same_kind_of_turn_in_another_band_confirms():
    assert two_bands(WEAK_PEAK, WEAK_DIP) == ["unclear", "unclear"]
    assert two_bands(WEAK_PEAK, (10e3, 10e3, 10e3)) == ["unclear", "steady"]


def test_a_noisy_brighter_night_does_not_hide_a_peak():
    rows = [mock_row(61360.1), mock_row(61361.1, flux=20e3),
            mock_row(61362.1, flux=25e3, err=9e3), mock_row(61363.1)]
    trend = build_history(rows)["trends"][0]
    assert (trend["direction"], trend["turn_flux_ujy"]) == ("peaked", 20.0)


@pytest.mark.parametrize("fluxes", [
    WEAK_PEAK, WEAK_DIP,
    (10e3, 11.5e3, 8.5e3, 10e3),     # signs of both, no net change
    (20e3, 15e3, 17e3),              # fading, with signs of a dip
    (10e3, 14e3, 12e3),              # brightening, with signs of a peak
    (20e3, 23e3, 14.8e3, 17e3),      # fading, with signs of both
    (-20e3, -17e3, -20e3),
])
def test_unconfirmed_signs_make_the_direction_unclear(fluxes):
    trend = nightly(*fluxes)
    assert (trend["direction"], trend["percent_change"]) == ("unclear", None)
    assert "turn_night" not in trend


@pytest.mark.parametrize("fluxes,direction,percent", [
    ((10e3, 11.5e3, 8e3, 5e3), "fading", -50.0),        # a small early bump
    ((10e3, 8.5e3, 15e3, 20e3), "brightening", 100.0),  # a small early dip
    ((-20e3, -17e3, -30e3), "fading", None),
])
def test_an_unconfirmed_bump_against_the_net_change_does_not_hide_it(fluxes, direction, percent):
    trend = nightly(*fluxes)
    assert (trend["direction"], trend["percent_change"]) == (direction, percent)


def test_a_turn_uses_the_median_of_the_middle_night_too():
    bright = [mock_row(61361.1 + n / 100, flux=f) for n, f in enumerate((10e3, 10.1e3, 90e3))]
    history = build_history([mock_row(61360.1), *bright, mock_row(61362.1)])
    assert history["trends"][0]["direction"] == "steady"


def test_a_trend_uses_the_median_of_each_night():
    history = build_history([
        *[mock_row(61360 + i / 100, flux=f) for i, f in enumerate((10000.0, 10100.0, 90000.0), 10)],
        mock_row(61370.1, flux=5050.0),
    ])
    assert trends(history) == {"r": ("fading", -50.0)}


def test_a_night_in_chile_is_not_split_at_midnight_utc():
    # 23:30 UTC and 00:30 UTC, one hour apart: one evening in Chile.
    before, after = 61360 + 23.5 / 24, 61361 + 0.5 / 24
    assert observing_night(before) == observing_night(after) == date(2026, 11, 16)
    assert build_history([mock_row(before), mock_row(after, flux=99.0)])["trends"] == []
    # The start and end of the longest winter night are still one night.
    assert observing_night(61200 + 22 / 24) == observing_night(61201 + 11.5 / 24)


def test_one_detection_has_a_point_and_no_trend():
    history = build_history([mock_row(id_=int(ALERT))])
    assert history["total_sightings"] == 1
    assert [p["id"] for p in history["points"]] == [ALERT]
    assert history["trends"] == []


def test_rows_missing_a_value_are_unusable_not_not_comparable():
    missing = [{**mock_row(), key: None} for key in
               ("r:midpointMjdTai", "r:band", "r:psfFlux", "r:psfFluxErr")]
    history = build_history([*missing, {**mock_row(), "r:psfFlux": float("nan")}, mock_row()])
    assert (history["total_sightings"], history["unusable"]) == (6, 5)
    assert (len(history["points"]), history["not_comparable"]) == (1, 0)


def test_times_are_converted_from_tai_and_points_are_in_order():
    # MJD 61403.5 TAI is 12:00:00 TAI, 37 seconds later than the same UTC reading.
    history = build_history([mock_row(61403.5), mock_row(61400.5)])
    assert [p["time"] for p in history["points"]] == [
        "2026-12-26T11:59:23.000+00:00", "2026-12-29T11:59:23.000+00:00",
    ]
    assert history["first_seen"] == "2026-12-26T11:59:23.000+00:00"


def test_first_seen_counts_sightings_that_cannot_be_compared():
    assert build_history(AFMB_ON_2026_12_29)["first_seen"].startswith("2026-10-30T03:15")


def test_empty_history():
    assert build_history([]) == {
        "total_sightings": 0, "first_seen": None, "points": [],
        "not_comparable": 0, "unusable": 0, "trends": [],
    }


# ── Routes ────────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _quick_and_unlimited(monkeypatch):
    monkeypatch.setattr(rubin_lookups, "RETRY_DELAY_SECONDS", 0)
    limiter.reset()
    yield
    limiter.reset()
    app.dependency_overrides.pop(get_db, None)


def use_database(row):
    """A MOCK session whose one query returns ``row``."""
    session = AsyncMock()
    session.execute.return_value = MagicMock(one_or_none=MagicMock(return_value=row))

    async def _db():
        yield session

    app.dependency_overrides[get_db] = _db
    return session


@pytest.fixture
def session():
    return use_database(MagicMock(external_id=ALERT, object_id=OBJECT, ra=44.13, dec=-31.88))


async def get(path):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(path)


@pytest.mark.parametrize("kind,fink_kind", rubin_lookups.IMAGE_KINDS.items())
async def test_image_is_passed_through_and_cached_for_a_day(session, httpx_mock, kind, fink_kind):
    httpx_mock.add_response(content=DIFFERENCE_PNG, headers={"content-type": "image/png"})
    response = await get(f"{BASE}/images/{kind}")
    assert response.status_code == 200
    assert response.content == DIFFERENCE_PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=86400"
    url = httpx_mock.get_request().url
    assert url.host == "api.lsst.fink-portal.org"
    assert dict(url.params) == {"diaSourceId": ALERT, "kind": fink_kind, "output-format": "PNG"}


async def test_sky_uses_the_stored_position_whatever_the_caller_adds(session, httpx_mock):
    httpx_mock.add_response(content=MOCK_JPEG, headers={"content-type": "image/jpeg"})
    response = await get(f"{BASE}/sky?ra=1&dec=2&hips=other&url=http://evil.example")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "public, max-age=86400"
    url = httpx_mock.get_request().url
    assert url.host == "alasky.cds.unistra.fr"
    assert dict(url.params) == {
        "hips": "CDS/P/DSS2/color", "projection": "TAN", "width": "1040", "height": "780",
        "fov": "0.2", "format": "jpg", "ra": "44.13", "dec": "-31.88",
    }


async def test_history_asks_for_the_stored_object_and_is_cached_for_15_minutes(session, httpx_mock):
    httpx_mock.add_response(json=AFMB_ON_2026_12_29)
    response = await get(f"{BASE}/history?diaObjectId=5")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=900"
    assert httpx_mock.get_request().url.params["diaObjectId"] == OBJECT
    body = response.json()
    assert (body["object_id"], body["total_sightings"], len(body["points"])) == (OBJECT, 38, 29)


async def test_ids_survive_javascript(session, httpx_mock):
    # JavaScript reads every JSON number as a 64-bit float. As a number this ID
    # changes; as a string it cannot.
    assert int(float(ALERT)) != int(ALERT)
    httpx_mock.add_response(json=AFMB_ALL)
    raw = (await get(f"{BASE}/history")).text
    as_javascript_reads_it = json.loads(raw, parse_int=float)
    ids = [point["id"] for point in as_javascript_reads_it["points"]]
    assert ALERT in ids
    assert all(isinstance(i, str) for i in [*ids, as_javascript_reads_it["object_id"]])
    assert ids == [str(p["r:diaSourceId"]) for p in reversed(AFMB_ALL) if str(p["r:diaSourceId"]) in ids]


async def test_empty_history_is_a_normal_answer(session, httpx_mock):
    httpx_mock.add_response(json=[])
    response = await get(f"{BASE}/history")
    assert (response.status_code, response.json()["total_sightings"]) == (200, 0)


@pytest.mark.parametrize("path", IMAGE_ROUTES)
@pytest.mark.parametrize("content,content_type", [
    (b"", "image/png"),                        # what Fink really sends for an unknown alert
    (DIFFERENCE_PNG, "text/html"),
    (b"<html>not an image</html>", "image/png"),
])
async def test_an_answer_that_is_not_an_image_is_404_and_not_cached(
    session, httpx_mock, path, content, content_type
):
    httpx_mock.add_response(content=content, headers={"content-type": content_type})
    response = await get(path)
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("path", ALL_ROUTES)
async def test_a_timeout_is_a_502_logged_with_its_type_and_not_retried(
    session, httpx_mock, caplog, path
):
    httpx_mock.add_exception(httpx.ReadTimeout(""))
    with caplog.at_level(logging.WARNING):
        response = await get(path)
    assert response.status_code == 502
    assert response.headers["cache-control"] == "no-store"
    assert "could not be loaded right now" in response.json()["detail"]
    assert "ReadTimeout" in caplog.text and "ReadTimeout" not in response.text
    assert len(httpx_mock.get_requests()) == 1


async def test_a_slow_trickle_is_cut_off_too(session, httpx_mock, monkeypatch, caplog):
    import asyncio

    async def trickle(request):
        await asyncio.sleep(5)

    monkeypatch.setattr(rubin_lookups, "FINK_TIMEOUT_SECONDS", 0.05)
    httpx_mock.add_callback(trickle)
    assert (await get(f"{BASE}/history")).status_code == 502
    assert "TimeoutError" in caplog.text


@pytest.mark.parametrize("path", ALL_ROUTES)
async def test_502_then_success(session, httpx_mock, path):
    httpx_mock.add_response(status_code=502)
    if path.endswith("history"):
        httpx_mock.add_response(json=AFMB_ALL)
    else:
        httpx_mock.add_response(content=DIFFERENCE_PNG, headers={"content-type": "image/png"})
    assert (await get(path)).status_code == 200


async def test_a_network_error_is_retried_once_only(session, httpx_mock, caplog):
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    assert (await get(f"{BASE}/images/science")).status_code == 502
    assert len(httpx_mock.get_requests()) == 2
    assert "ConnectError" in caplog.text


@pytest.mark.parametrize("status,requests", [
    (429, 2), (502, 2), (503, 2), (504, 2), (500, 1), (400, 1), (302, 1),
])
async def test_which_statuses_are_retried(session, httpx_mock, status, requests):
    for _ in range(requests):
        httpx_mock.add_response(status_code=status)
    assert (await get(f"{BASE}/images/science")).status_code == 502
    assert len(httpx_mock.get_requests()) == requests


@pytest.mark.parametrize("answer", [{"text": "<html>"}, {"json": {"error": "x"}}, {"json": ["x"]}])
async def test_an_unreadable_history_is_a_502_not_an_empty_one(session, httpx_mock, answer):
    httpx_mock.add_response(**answer)
    assert (await get(f"{BASE}/history")).status_code == 502


@pytest.mark.parametrize("path", ALL_ROUTES)
async def test_the_session_is_closed_before_the_outside_service_is_asked(httpx_mock, path):
    session = use_database(MagicMock(external_id=ALERT, object_id=OBJECT, ra=1.0, dec=2.0))
    closed_when_asked = []

    def answer(request):
        closed_when_asked.append(session.close.await_count)
        return httpx.Response(500)

    httpx_mock.add_callback(answer)
    await get(path)
    assert closed_when_asked == [1]


@pytest.mark.parametrize("path", ALL_ROUTES)
async def test_an_alert_we_do_not_have_is_404_without_asking_anyone(httpx_mock, path):
    use_database(None)
    response = await get(path)
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert httpx_mock.get_requests() == []


async def test_an_invalid_kind_is_refused_without_a_query(session, httpx_mock):
    assert (await get(f"{BASE}/images/Science%26x=1")).status_code == 422
    assert (await get(f"{BASE}/images/other")).status_code == 422
    session.execute.assert_not_awaited()
    assert httpx_mock.get_requests() == []


async def test_missing_position_or_object_id_is_404(httpx_mock):
    use_database(MagicMock(external_id=ALERT, object_id=None, ra=None, dec=None))
    assert (await get(f"{BASE}/sky")).status_code == 404
    assert (await get(f"{BASE}/history")).status_code == 404
    assert httpx_mock.get_requests() == []


def test_the_limits_allow_as_many_page_views_as_the_detail_route():
    def limit(name):
        return str(limiter._route_limits[f"app.api.alerts_live.{name}"][0].limit)

    assert limit("get_live_alert_detail") == "60 per 1 minute"
    assert limit("get_rubin_sky") == limit("get_rubin_history") == "60 per 1 minute"
    assert limit("get_rubin_image") == "180 per 1 minute"      # three per page


async def test_the_lookup_against_a_real_database(pg):
    """Unknown and ZTF alerts are 404, and the 18-digit object ID stays exact."""
    pg.sql("INSERT INTO alert_sources (name, display_name) VALUES ('t_rubin', 'x'), ('t_ztf', 'x')")
    for source, external_id, alert_type, payload in (
        ("t_rubin", ALERT, "lsst_fink", {"r:diaObjectId": int(OBJECT)}),
        ("t_ztf", "3444419073915015052", "ztf_fink", {"i:objectId": "ZTF26aavkpsy"}),
    ):
        pg.sql(
            "INSERT INTO alerts_live (source_id, external_id, ra, dec, alert_type, raw_payload)"
            " SELECT id, %s, 44.13, -31.88, %s, %s FROM alert_sources WHERE name = %s",
            (external_id, alert_type, json.dumps(payload), source),
        )
    make_session = pg.sessionmaker()

    async with make_session() as db:
        alert = await alerts_live._load_rubin_alert(ALERT, db)
        assert alert == (ALERT, OBJECT, 44.13, -31.88)
        assert not db.in_transaction()
    for absent in ("3444419073915015052", "1", "../cutouts"):
        async with make_session() as db:
            with pytest.raises(alerts_live.HTTPException) as refused:
                await alerts_live._load_rubin_alert(absent, db)
            assert refused.value.status_code == 404
