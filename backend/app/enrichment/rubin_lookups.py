"""On-demand lookups for one Rubin alert: its images, a star field, its history.

Nothing here is stored. Rubin's own images and the object's brightness history
come from Fink; the star field is the Digitized Sky Survey, served by CDS.

Callers pass an ID or a position read from our own database, never one a visitor
typed (see app/api/alerts_live.py), so these functions cannot be used to fetch
arbitrary addresses.

The history calculations are pure functions with no network.
"""

import asyncio
import logging
import math
from collections import defaultdict
from datetime import date, timedelta, timezone
from functools import lru_cache
from statistics import median
from typing import Any, Optional

import httpx
from astropy.time import Time

logger = logging.getLogger(__name__)

FINK_API_URL = "https://api.lsst.fink-portal.org/api/v1"
SKY_API_URL = "https://alasky.cds.unistra.fr/hips-image-services/hips2fits"

FINK_TIMEOUT_SECONDS = 10.0
SKY_TIMEOUT_SECONDS = 15.0
RETRY_DELAY_SECONDS = 0.5
RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})

# Our URL word -> Fink's spelling. Fink answers any other spelling with a 500.
IMAGE_KINDS = {"science": "Science", "template": "Template", "difference": "Difference"}

SKY_WIDTH, SKY_HEIGHT = 1040, 780
SKY_FOV_DEG = 0.2

_TEMPLATE_COLUMNS = (
    "r:templateVersion", "r:templateMjdMin", "r:templateMjdMean", "r:templateMjdMax",
)
HISTORY_COLUMNS = (
    "r:diaSourceId", "r:midpointMjdTai", "r:band", "r:psfFlux", "r:psfFluxErr",
    *_TEMPLATE_COLUMNS,
)

_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


class UpstreamError(Exception):
    """The outside service failed, timed out, or sent something unreadable."""


class ImageNotAvailable(Exception):
    """The service answered, but not with an image."""


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _ssl_context():
    # Loading the certificate store is slow, and a page view makes five requests.
    return httpx.create_ssl_context()


async def _get(url: str, params: dict, timeout: float) -> httpx.Response:
    """GET with a hard time limit per attempt and at most one retry.

    Retries a network error, 429, 502, 503 or 504. A timeout is not retried: the
    visitor has already waited the full limit. httpx's own timeout restarts with
    every chunk received, so asyncio.timeout caps the whole attempt.
    """
    async with httpx.AsyncClient(timeout=timeout, verify=_ssl_context()) as client:
        for last_attempt in (False, True):
            try:
                async with asyncio.timeout(timeout):
                    response = await client.get(url, params=params)
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise UpstreamError(f"{type(exc).__name__} (limit {timeout:g} s)") from exc
            except httpx.RequestError as exc:
                if last_attempt or not isinstance(exc, httpx.TransportError):
                    raise UpstreamError(f"{type(exc).__name__}: {exc}") from exc
            else:
                if response.status_code == 200:
                    return response
                if last_attempt or response.status_code not in RETRYABLE_STATUSES:
                    raise UpstreamError(f"HTTPStatusError: HTTP {response.status_code}")
            await asyncio.sleep(RETRY_DELAY_SECONDS)
    raise AssertionError("unreachable")


def _checked_image(response: httpx.Response) -> tuple[bytes, str]:
    """(bytes, media type), or ImageNotAvailable.

    Fink answers an unknown alert with 200, image/png and zero bytes, so neither
    the status nor the content type is enough.
    """
    content = response.content
    declared = response.headers.get("content-type", "")
    if not content:
        raise ImageNotAvailable("zero bytes")
    if not declared.lower().startswith("image/"):
        raise ImageNotAvailable(f"content type {declared!r}")
    for signature, media_type in _IMAGE_SIGNATURES:
        if content.startswith(signature):
            return content, media_type
    raise ImageNotAvailable("not a PNG or JPEG")


async def fetch_rubin_image(source_id: str, kind: str) -> tuple[bytes, str]:
    """One of Rubin's three images of an alert. ``kind`` is a key of IMAGE_KINDS."""
    return _checked_image(await _get(
        f"{FINK_API_URL}/cutouts",
        {"diaSourceId": source_id, "kind": IMAGE_KINDS[kind], "output-format": "PNG"},
        FINK_TIMEOUT_SECONDS,
    ))


async def fetch_sky_image(ra: float, dec: float) -> tuple[bytes, str]:
    """The Digitized Sky Survey around a position, 0.2 degrees wide."""
    return _checked_image(await _get(
        SKY_API_URL,
        {
            "hips": "CDS/P/DSS2/color", "projection": "TAN",
            "width": SKY_WIDTH, "height": SKY_HEIGHT, "fov": SKY_FOV_DEG,
            "format": "jpg", "ra": ra, "dec": dec,
        },
        SKY_TIMEOUT_SECONDS,
    ))


async def fetch_detections(object_id: str) -> list[dict]:
    """Every detection Fink has of a Rubin object. Unknown objects give []."""
    response = await _get(
        f"{FINK_API_URL}/sources",
        {
            "diaObjectId": object_id,
            "columns": ",".join(HISTORY_COLUMNS),
            "output-format": "json",
        },
        FINK_TIMEOUT_SECONDS,
    )
    try:
        rows = response.json()
    except ValueError as exc:
        raise UpstreamError(f"{type(exc).__name__}: the history is not JSON") from exc
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise UpstreamError("the history is not a list of detections")
    return rows


# ---------------------------------------------------------------------------
# Brightness history (pure functions)
# ---------------------------------------------------------------------------

# A change between two nights is real if it is more than this many times their
# combined error, and more than this fraction of the earlier night's brightness.
TREND_MIN_SIGMA = 3.0
TREND_MIN_FRACTION = 0.10


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _is_usable(row: dict) -> bool:
    error = _number(row.get("r:psfFluxErr"))
    return (
        row.get("r:diaSourceId") is not None
        and _number(row.get("r:midpointMjdTai")) is not None
        and isinstance(row.get("r:band"), str) and row["r:band"] != ""
        and _number(row.get("r:psfFlux")) is not None
        and error is not None and error > 0
    )


def _template_of(row: dict) -> Optional[tuple]:
    """What identifies the older photo a detection was compared with, or None.

    Version 0 is a real version, so only null counts as missing.
    """
    template = tuple(_number(row.get(column)) for column in _TEMPLATE_COLUMNS)
    return None if None in template else template


def select_comparable(rows: list[dict]) -> tuple[list[dict], int, int]:
    """(comparable rows by time, how many were not comparable, how many unusable).

    Flux is measured against an older photo, and Rubin replaces those photos, so
    fluxes from two different ones cannot be put on one scale. Each band keeps
    only the detections with the same photo as that band's newest detection. If
    Fink did not record the newest one's photo, the band keeps nothing.
    """
    usable = sorted(
        (row for row in rows if _is_usable(row)), key=lambda row: row["r:midpointMjdTai"]
    )
    newest_template = {row["r:band"]: _template_of(row) for row in usable}
    comparable = [
        row for row in usable
        if newest_template[row["r:band"]] is not None
        and _template_of(row) == newest_template[row["r:band"]]
    ]
    return comparable, len(usable) - len(comparable), len(rows) - len(usable)


def observing_night(mjd_tai: float) -> date:
    """The date on which the observing night began in Chile.

    Nights run from noon to noon at UTC-12, that is 12:00 to 12:00 UTC. That is
    Rubin's own convention ("day_obs"). In Chile 12:00 UTC is 08:00 or 09:00, after
    observing has ended all year, so no night is split. Midnight UTC is 20:00 or
    21:00 there, in the middle of an evening's observing.
    """
    return date(1858, 11, 17) + timedelta(days=math.floor(mjd_tai - 0.5))


def _median_with_error(rows: list[dict]) -> tuple[float, float]:
    """Median flux in microjanskys and its error.

    For one or two values the median is the mean. For more it is less precise than
    the mean by a factor of sqrt(pi/2).
    """
    n = len(rows)
    error = math.sqrt(sum((row["r:psfFluxErr"] / 1000) ** 2 for row in rows)) / n
    if n > 2:
        error *= math.sqrt(math.pi / 2)
    return median(row["r:psfFlux"] / 1000 for row in rows), error


def _really_above(high: tuple[float, float], low: tuple[float, float], earlier: float) -> bool:
    """Whether one night's (median, error) is brighter than another's beyond doubt.
    ``earlier`` is the flux of whichever night came first."""
    rise = high[0] - low[0]
    return (
        rise > TREND_MIN_SIGMA * math.hypot(high[1], low[1])
        and rise > TREND_MIN_FRACTION * abs(earlier)
    )


def band_trend(band: str, rows: list[dict]) -> Optional[dict]:
    """How one band moved from its first observing night to its last, or None with
    only one night.

    peaked: the brightest night in between is really above the first, and the last
    is really below it. dipped: the same, upside down. varied: both. Otherwise the
    first and last nights decide between brightening, fading and steady. Fluxes are
    compared as they are: also below zero, higher is brighter.
    """
    by_night: dict[date, list[dict]] = defaultdict(list)
    for row in rows:
        by_night[observing_night(row["r:midpointMjdTai"])].append(row)
    if len(by_night) < 2:
        return None

    nights = [(night, _median_with_error(by_night[night])) for night in sorted(by_night)]
    (first_night, first), *between, (last_night, last) = nights

    direction, turn = "steady", None
    if _really_above(last, first, earlier=first[0]):
        direction = "brightening"
    elif _really_above(first, last, earlier=first[0]):
        direction = "fading"
    if between:
        peak = max(between, key=lambda night: night[1][0])
        dip = min(between, key=lambda night: night[1][0])
        peaked = (
            _really_above(peak[1], first, earlier=first[0])
            and _really_above(peak[1], last, earlier=peak[1][0])
        )
        dipped = (
            _really_above(first, dip[1], earlier=first[0])
            and _really_above(last, dip[1], earlier=dip[1][0])
        )
        if peaked and dipped:
            direction = "varied"
        elif peaked:
            direction, turn = "peaked", peak
        elif dipped:
            direction, turn = "dipped", dip

    # One percentage cannot describe a turn.
    has_percent = (
        direction in ("brightening", "fading", "steady") and first[0] > 0 and last[0] > 0
    )
    trend = {
        "band": band,
        "direction": direction,
        "percent_change": (
            round(100 * (last[0] - first[0]) / first[0], 1) if has_percent else None
        ),
        "first_night": first_night.isoformat(),
        "last_night": last_night.isoformat(),
        "first_flux_ujy": round(first[0], 4),
        "last_flux_ujy": round(last[0], 4),
    }
    if turn:
        trend["turn_night"] = turn[0].isoformat()
        trend["turn_flux_ujy"] = round(turn[1][0], 4)
    return trend


def _utc_iso(mjds_tai: list[float]) -> list[str]:
    """MJDs in TAI, as Rubin sends them, to UTC (37 seconds earlier since 2017)."""
    if not mjds_tai:
        return []
    times = Time(mjds_tai, format="mjd", scale="tai").utc.to_datetime(timezone=timezone.utc)
    return [time.isoformat(timespec="milliseconds") for time in times]


def build_history(rows: list[dict]) -> dict:
    """The history response from Fink's detections. IDs leave as strings: they
    have 18 digits, more than a JavaScript number can hold."""
    comparable, not_comparable, unusable = select_comparable(rows)
    all_times = [
        mjd for mjd in (_number(row.get("r:midpointMjdTai")) for row in rows) if mjd is not None
    ]
    by_band: dict[str, list[dict]] = defaultdict(list)
    for row in comparable:
        by_band[row["r:band"]].append(row)

    return {
        "total_sightings": len(rows),
        "first_seen": _utc_iso([min(all_times)])[0] if all_times else None,
        "points": [
            {
                "id": str(row["r:diaSourceId"]),
                "time": time,
                "band": row["r:band"],
                "flux_ujy": round(row["r:psfFlux"] / 1000, 6),
                "flux_err_ujy": round(row["r:psfFluxErr"] / 1000, 6),
            }
            for row, time in zip(
                comparable, _utc_iso([row["r:midpointMjdTai"] for row in comparable])
            )
        ],
        "not_comparable": not_comparable,
        "unusable": unusable,
        "trends": [
            trend for band in sorted(by_band, key=_band_order)
            if (trend := band_trend(band, by_band[band])) is not None
        ],
    }


def _band_order(band: str) -> tuple[int, str]:
    """Rubin's filters from blue to infrared, anything else after them."""
    index = "ugrizy".find(band)
    return (index if index >= 0 else 6, band)
