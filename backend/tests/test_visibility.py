"""
Tests for _compute_visibility in app/api/alerts.py, used by the follow-up planner
and by GET /api/alerts/{oid}/visibility. Real astropy, no network, no database.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import alerts as alerts_api
from app.api.alerts import _compute_visibility
from app.database import get_db
from app.main import app
from app.models.models import Object

DEVASTHAL = (29.3617, 79.6862, 2450.0)
MAUNA_KEA = (19.8208, -155.4681, 4205.0)
KIRUNA = (67.84, 20.42, 420.0)  # inside the Arctic Circle
SOUTH_POLE = (-89.99, 0.0, 2835.0)
ORION_NEBULA = (83.8, -5.4)  # well up on December nights
DAYTIME_TARGET = (266.4, -5.0)  # close to the Sun in December


def _utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _dark_window(vis):
    return datetime.fromisoformat(vis["dark_start"]), datetime.fromisoformat(vis["dark_end"])


def _assert_close(actual, expected, minutes=15):
    assert abs(actual - _utc(expected)) <= timedelta(minutes=minutes), actual


@pytest.fixture
def at(monkeypatch):
    """Set the current time seen by the visibility code."""

    def set_now(text):
        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return _utc(text)

        monkeypatch.setattr(alerts_api, "datetime", FakeDatetime)

    return set_now


# ---------------------------------------------------------------------------
# One continuous night
# ---------------------------------------------------------------------------

def test_devasthal_dark_window_is_one_night():
    """It used to run from 00:00 to 00:00 the next day, joining two half nights."""
    dark_start, dark_end = _dark_window(
        _compute_visibility(*ORION_NEBULA, *DEVASTHAL, "2026-12-22")
    )
    _assert_close(dark_start, "2026-12-22T13:15")
    _assert_close(dark_end, "2026-12-23T00:05")


def test_western_site_night_starts_on_the_local_date():
    """The evening of 22 December in Hawaii is 23 December in UTC."""
    dark_start, dark_end = _dark_window(
        _compute_visibility(*ORION_NEBULA, *MAUNA_KEA, "2026-12-22")
    )
    _assert_close(dark_start, "2026-12-23T05:10")
    _assert_close(dark_end, "2026-12-23T15:30")


@pytest.mark.parametrize(
    "site, now, dark_start",
    [
        (DEVASTHAL, "2026-12-22T08:00", "2026-12-22T13:15"),  # afternoon: next night
        (DEVASTHAL, "2026-12-22T18:00", "2026-12-22T13:15"),  # before local midnight
        (DEVASTHAL, "2026-12-22T23:00", "2026-12-22T13:15"),  # after local midnight
        (DEVASTHAL, "2026-12-23T03:00", "2026-12-23T13:15"),  # morning: next night
        (MAUNA_KEA, "2026-12-23T03:00", "2026-12-23T05:10"),
        (MAUNA_KEA, "2026-12-23T14:00", "2026-12-23T05:10"),
        (MAUNA_KEA, "2026-12-23T18:00", "2026-12-24T05:10"),
    ],
)
def test_tonight_is_the_night_in_progress_otherwise_the_next(at, site, now, dark_start):
    at(now)
    actual, dark_end = _dark_window(_compute_visibility(*ORION_NEBULA, *site, None))
    _assert_close(actual, dark_start)
    assert dark_end - actual < timedelta(hours=12)
    assert dark_end > _utc(now)


# ---------------------------------------------------------------------------
# Peak altitude and observable time
# ---------------------------------------------------------------------------

def test_peak_altitude_ignores_daylight():
    """This target peaks at 55 degrees in daylight and is down all night."""
    vis = _compute_visibility(*DAYTIME_TARGET, *DEVASTHAL, "2026-12-22")
    assert vis["max_altitude"] < 0
    assert vis["observable"] is False
    assert vis["observable_hours"] == 0


@pytest.mark.parametrize("site", [DEVASTHAL, MAUNA_KEA], ids=["devasthal", "mauna-kea"])
def test_observable_hours_are_finer_than_hourly_and_fit_the_night(site):
    vis = _compute_visibility(*ORION_NEBULA, *site, "2026-12-22")
    dark_start, dark_end = _dark_window(vis)
    assert vis["observable"] is True
    assert vis["observable_hours"] % 1 != 0  # the old code counted whole hours
    assert 6 < vis["observable_hours"] <= (dark_end - dark_start) / timedelta(hours=1)


def test_observable_needs_a_full_hour_above_the_limit():
    """
    Declination -29.1 culminates about 31.5 degrees up at Devasthal. Moving in
    right ascension moves the time above 30 degrees into and out of darkness.
    """
    hours = {}
    for ra in range(0, 360, 10):
        vis = _compute_visibility(ra, -29.1, *DEVASTHAL, "2026-12-22")
        hours[ra] = vis["observable_hours"]
        assert vis["observable"] is (vis["observable_hours"] >= 1)
    assert any(0 < h < 1 for h in hours.values())
    assert any(h >= 1 for h in hours.values())


# ---------------------------------------------------------------------------
# Unusual nights
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("date", ["2026-06-21", None], ids=["dated", "tonight"])
def test_high_latitude_summer_has_no_darkness(at, date):
    at("2026-06-21T23:00")
    vis = _compute_visibility(266.4, 60.0, *KIRUNA, date)
    assert vis["dark_start"] is None
    assert vis["dark_end"] is None
    assert vis["max_altitude"] is None
    assert vis["observable"] is False
    assert vis["observable_hours"] == 0
    assert len(vis["hourly_altitudes"]) == 25


def test_polar_night_is_dark_all_day():
    vis = _compute_visibility(83.8, -60.0, *SOUTH_POLE, "2026-06-21")
    dark_start, dark_end = _dark_window(vis)
    assert dark_end - dark_start == timedelta(hours=24)
    assert vis["observable_hours"] == 24


def test_hourly_altitudes_keep_their_shape():
    vis = _compute_visibility(*ORION_NEBULA, *DEVASTHAL, "2026-12-22")
    points = vis["hourly_altitudes"]
    assert len(points) == 25
    assert all(set(p) == {"time", "altitude", "sun_altitude"} for p in points)
    times = [datetime.fromisoformat(p["time"]) for p in points]
    assert {b - a for a, b in zip(times, times[1:])} == {timedelta(hours=1)}
    dark_start, dark_end = _dark_window(vis)
    assert times[0] < dark_start < dark_end < times[-1]  # the whole night is charted


def test_moon_separation_is_measured_from_the_site():
    """
    On 22 December 2026 the Moon is near RA 70.3, Dec +27.0, which is 35 degrees
    from the Orion Nebula. Measured from the solar system's centre it came out as 29.5.
    """
    vis = _compute_visibility(*ORION_NEBULA, *DEVASTHAL, "2026-12-22")
    assert vis["moon_separation"] == pytest.approx(35, abs=1.5)


# ---------------------------------------------------------------------------
# GET /api/alerts/{oid}/visibility: the date parameter
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "date, status",
    [
        ("tomorrow", 422), ("22-12-2026", 422), ("2026-02-30", 422), ("", 422),
        ("2026-12-22", 200), ("2026-12-22T18:00:00", 200), (None, 200),
    ],
)
async def test_an_unreadable_date_is_rejected(monkeypatch, date, status):
    asked = []
    monkeypatch.setattr(alerts_api, "_compute_visibility", lambda *a: asked.append(a[-1]) or {})
    session = MagicMock()
    session.execute = AsyncMock()
    session.execute.return_value.scalar_one_or_none = lambda: Object(
        oid="ZTF26aavkpsy", ra=83.8, dec=-5.4
    )

    async def mock_db():
        yield session

    app.dependency_overrides[get_db] = mock_db
    params = {"lat": 29.36, "lon": 79.69} | ({} if date is None else {"date": date})
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/alerts/ZTF26aavkpsy/visibility", params=params)
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == status
    assert asked == ([date] if status == 200 else [])
    if status == 422:
        assert "ISO date" in response.json()["detail"]
