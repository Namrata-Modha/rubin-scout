"""
Paging tests for LsstFinkIngestionService._fetch_tag_window against a fake Fink.

The fake answers each request from a fixed set of alerts, as the real API does:
it filters by startdate and stopdate, sorts newest first and cuts at n. Nothing
here hard-codes a page. A hard-coded second page would contain the alerts that
the real API leaves out, which is how the page-boundary loss went unnoticed
(docs/lsst-ingestion-recovery.md, "Alerts lost at page boundaries").
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ingestion.lsst_service import (
    LSST_TAGS,
    MAX_PAGES_PER_TAG,
    MAX_WINDOW_SPAN,
    PAGE_SIZE,
    LsstFinkIngestionService,
    _mjd_to_datetime,
)

TAG = "most_likely_sn"
SECOND = 1 / 86400
START_MJD = 61406.25
START_DT = _mjd_to_datetime(START_MJD)
STOP_DT = START_DT + timedelta(minutes=30)
# Shortest time between two visits seen on Fink, in seconds.
VISIT_GAP = 37


# How far Fink's date filters were seen to be off, in days: see FakeFink.
DATE_ERROR = 5e-6 * SECOND


def _request_time_to_mjd(value: str, floor_to_ms: bool = True) -> float:
    dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc)
    if floor_to_ms:
        dt = dt.replace(microsecond=dt.microsecond // 1000 * 1000)
    return 40587 + (dt - datetime(1970, 1, 1, tzinfo=timezone.utc)) / timedelta(days=1)


class FakeFink:
    """`exposures` is a list of (seconds after START_MJD, number of alerts).

    Fink's date filters are not exact to the microsecond, and which way they are
    off differs per exposure (measured live, 2026-07-14 and 2027-01-01):

    - For many exposures a stopdate equal to the exposure's own timestamp, or a
      few microseconds after it, still excludes the exposure. One 1 millisecond
      after always included it. This is the default here: what is below a
      millisecond is dropped.
    - For others a stopdate a few microseconds BEFORE the timestamp still returns
      the exposure, and a startdate that close before it already excludes it.
      `dates_run_early` gives every exposure this behaviour, up to 5 microseconds.

    Fink also leaves out every alert whose MJD begins with all the digits of the
    startdate's MJD, so a startdate of x.25 loses x.25 to x.26.
    `startdate_drops_prefix` turns that on.
    """

    def __init__(
        self, monkeypatch, exposures, fail_requests=(), ignore_stopdate=False,
        dates_run_early=False, startdate_drops_prefix=False,
    ):
        self.alerts = []
        for seconds, count in exposures:
            for _ in range(count):
                self.alerts.append({
                    "r:diaObjectId": 1,
                    "r:diaSourceId": len(self.alerts) + 1,
                    "r:ra": 10.0,
                    "r:dec": -10.0,
                    "r:midpointMjdTai": START_MJD + seconds * SECOND,
                })
        self.alerts.sort(key=lambda a: a["r:midpointMjdTai"], reverse=True)
        self.requests = 0
        self._fail_requests = fail_requests
        self._ignore_stopdate = ignore_stopdate
        self._dates_run_early = dates_run_early
        self._startdate_drops_prefix = startdate_drops_prefix
        monkeypatch.setattr(LsstFinkIngestionService, "_fetch_page", self._answer)

    async def _answer(self, tag, start, stop, n=PAGE_SIZE):
        """Same contract as _fetch_page: a list of alerts, or None on an error."""
        self.requests += 1
        if self.requests in self._fail_requests:
            return None
        if self._dates_run_early:
            start = _request_time_to_mjd(start, floor_to_ms=False) + DATE_ERROR
            stop = _request_time_to_mjd(stop, floor_to_ms=False) + DATE_ERROR
        else:
            start, stop = _request_time_to_mjd(start), _request_time_to_mjd(stop)
        found = [
            a for a in self.alerts
            if start <= a["r:midpointMjdTai"]
            and (self._ignore_stopdate or a["r:midpointMjdTai"] < stop)
        ]
        if self._startdate_drops_prefix:
            found = [
                a for a in found if not repr(a["r:midpointMjdTai"]).startswith(repr(start))
            ]
        return [dict(a) for a in found[:n]]

    @property
    def ids(self):
        return {a["r:diaSourceId"] for a in self.alerts}


async def _fetch(stop_dt=STOP_DT):
    alerts, exhausted, _reached = await LsstFinkIngestionService()._fetch_tag_window(
        TAG, START_DT, stop_dt
    )
    return [a["r:diaSourceId"] for a in alerts], exhausted


def _assert_complete(fink, ids, exhausted):
    missing = fink.ids - set(ids)
    assert not missing, f"{len(missing)} of {len(fink.ids)} alerts were never returned"
    assert len(ids) == len(set(ids)), "an alert was returned twice"
    assert exhausted is True


# a
async def test_page_ending_inside_an_exposure_loses_nothing(monkeypatch):
    # 500 alerts = all 300 of the newest exposure and 200 of the next one's 300.
    fink = FakeFink(monkeypatch, [(900, 300), (860, 300), (820, 100)])
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)


# b
async def test_several_split_exposures_in_a_row_lose_nothing(monkeypatch):
    fink = FakeFink(monkeypatch, [(100 + 40 * i, 217 + 7 * (i % 5)) for i in range(20)])
    ids, exhausted = await _fetch()
    assert fink.requests > 5
    _assert_complete(fink, ids, exhausted)


# c
@pytest.mark.parametrize("size", [PAGE_SIZE, PAGE_SIZE + 1, 2288])
@pytest.mark.parametrize("newer", [0, 300])
async def test_exposure_of_a_page_or_more_next_to_split_ones(monkeypatch, size, newer):
    """`newer` puts alerts in front of the large exposure, so that it is itself
    split by a page before the cluster branch sees it."""
    fink = FakeFink(monkeypatch, [(900, newer), (860, size), (820, 300), (780, 300), (740, 50)])
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)


@pytest.mark.parametrize(
    "exposures",
    [
        pytest.param([(900, 943), (860, 300), (820, 300), (780, 50)], id="one"),
        pytest.param([(900, 943), (860, 700), (820, 300), (780, 300)], id="two-in-a-row"),
    ],
)
async def test_paging_gets_past_a_recovered_cluster_when_fink_ignores_microseconds(
    monkeypatch, caplog, exposures
):
    """Stepping back 1 microsecond was not enough: Fink returned the recovered
    exposure again and the window never completed."""
    fink = FakeFink(monkeypatch, exposures, dates_run_early=True)
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)
    assert "paging cannot move past" not in caplog.text


async def test_exposure_exactly_between_two_windows_is_not_lost(monkeypatch):
    """One run's stop is the next run's start. Fink can leave an exposure at that
    very moment out of both, so a window asks from slightly before its start."""
    # 675 s is 1/128 day, which a float holds exactly.
    boundary = _mjd_to_datetime(START_MJD + 675 * SECOND)
    service = LsstFinkIngestionService()
    found = set()
    for early, start, stop in ((False, START_DT, boundary), (True, boundary, STOP_DT)):
        fink = FakeFink(
            monkeypatch, [(715, 5), (675, 20), (635, 5)], dates_run_early=early
        )
        alerts, exhausted, _reached = await service._fetch_tag_window(TAG, start, stop)
        assert exhausted is True
        found |= {a["r:diaSourceId"] for a in alerts}
    assert found == fink.ids


async def test_window_starting_on_a_round_time_loses_nothing(monkeypatch):
    """START_MJD is 61406.25, so these exposures all begin with its digits."""
    fink = FakeFink(monkeypatch, [(600, 20), (60, 20)], startdate_drops_prefix=True)
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)


# d
async def test_exposures_closer_than_the_overlap_are_complete_when_they_fit(monkeypatch):
    fink = FakeFink(monkeypatch, [(900, 350), (860.4, 100), (860, 100), (820, 300)])
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)


@pytest.mark.parametrize(
    "exposures, stop_after",
    [
        # The next page would be this same page again.
        pytest.param([(900, 50), (860.4, 300), (860, 300), (820, 10)], 1800, id="same-page"),
        # The cursor would move past the end of the window.
        pytest.param([(899.9, 300), (899.5, 300), (820, 10)], 900, id="past-window-end"),
        # The cursor would move back over a cluster that was already recovered.
        pytest.param([(860, 600), (859.6, 300), (859.4, 300), (820, 10)], 1800, id="past-cluster"),
    ],
)
async def test_exposures_closer_than_the_overlap_stop_as_not_exhausted(
    monkeypatch, exposures, stop_after
):
    """More alerts within one overlap than a page holds: paging cannot move on,
    so the tag must be reported as not exhausted, after only a few requests."""
    fink = FakeFink(monkeypatch, exposures)
    ids, exhausted = await _fetch(START_DT + timedelta(seconds=stop_after))
    assert exhausted is False
    assert fink.requests <= 4
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    "exposures", [[(900, 300), (860, 300)], [(900, 600)]], ids=["split-exposure", "cluster"]
)
async def test_a_repeated_page_stops_as_not_exhausted(monkeypatch, exposures):
    """If Fink keeps returning the same full page whatever the stopdate, paging
    stops instead of repeating it up to the page limit."""
    fink = FakeFink(monkeypatch, exposures, ignore_stopdate=True)
    _ids, exhausted = await _fetch()
    assert exhausted is False
    assert fink.requests <= 4


async def test_full_page_without_a_timestamp_is_not_exhausted():
    page = [{"r:diaSourceId": i, "r:midpointMjdTai": START_MJD + 0.01} for i in range(PAGE_SIZE)]
    page[-1]["r:midpointMjdTai"] = None
    service = LsstFinkIngestionService()
    service._fetch_page = AsyncMock(return_value=page)
    _alerts, exhausted, _reached = await service._fetch_tag_window(TAG, START_DT, STOP_DT)
    assert exhausted is False
    assert service._fetch_page.await_count == 1


# e
@pytest.mark.parametrize("seconds", [0, 0.5, 5], ids=["at-start", "within-overlap", "after"])
@pytest.mark.parametrize("size", [300, 600])
async def test_split_exposure_at_the_start_of_the_window(monkeypatch, seconds, size):
    fink = FakeFink(monkeypatch, [(60, 300), (seconds, size)])
    ids, exhausted = await _fetch()
    _assert_complete(fink, ids, exhausted)


# f
async def test_failed_second_page_is_not_exhausted_and_keeps_the_cursor(monkeypatch):
    fink = FakeFink(monkeypatch, [(900, 300), (860, 300)], fail_requests={2})
    ids, exhausted = await _fetch()
    assert exhausted is False
    assert len(ids) == PAGE_SIZE
    assert fink.requests == 2


async def test_run_with_a_failed_second_page_does_not_advance_the_cursor(
    monkeypatch,
):
    FakeFink(monkeypatch, [(900, 300), (860, 300)], fail_requests={2})
    service = LsstFinkIngestionService()
    monkeypatch.setattr(service, "_database_size_mb", AsyncMock(return_value=100.0))
    monkeypatch.setattr(service, "_get_window_start", AsyncMock(return_value=START_DT))
    monkeypatch.setattr(service, "_ensure_source", AsyncMock(return_value=1))
    monkeypatch.setattr(service, "_insert_alert", AsyncMock(return_value=1))
    session = AsyncMock()
    session.add = MagicMock()

    await service.ingest(session)

    log = session.add.call_args.args[0]
    assert log.status == "partial"
    assert log.cursor_position is None


async def test_a_full_window_of_visits_fits_in_the_page_limit(monkeypatch):
    """Each page may move on by only one exposure, because the split one is
    fetched again. The longest window must still drain, or it would be retried
    forever. Just over half a page per exposure is the worst case."""
    visits = int(MAX_WINDOW_SPAN.total_seconds() // VISIT_GAP)
    fink = FakeFink(monkeypatch, [(1 + VISIT_GAP * i, 260) for i in range(visits)])
    ids, exhausted = await _fetch()
    assert 20 < fink.requests <= MAX_PAGES_PER_TAG  # 20 was the limit before the overlap
    _assert_complete(fink, ids, exhausted)


async def test_one_alert_under_several_tags_is_still_returned_for_each(monkeypatch):
    fink = FakeFink(monkeypatch, [(900, 3)])
    service = LsstFinkIngestionService()
    for tag in LSST_TAGS:
        alerts, _exhausted, _reached = await service._fetch_tag_window(tag, START_DT, STOP_DT)
        assert {a["r:diaSourceId"] for a in alerts} == fink.ids
