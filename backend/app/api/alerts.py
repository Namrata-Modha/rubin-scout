"""
API routes for querying and exploring alerts.

Security:
- Rate limited: 60 req/min for reads
- Classification filter validated against allowlist
- OID validated against ZTF naming pattern
- All string inputs length-limited
- Parameterized queries only (no SQL injection risk)
"""

import asyncio
import logging
import math
from datetime import date, datetime, timedelta, timezone
from itertools import groupby
from typing import Optional

import astropy.units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_body, get_sun
from astropy.time import Time
from astropy.utils import iers
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, func, not_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Disable IERS-A network downloads so astropy never blocks on a remote fetch.
# The built-in IERS-B table (shipped with astropy) is accurate to ~1 arcsec,
# which is more than enough for visibility planning.
iers.conf.auto_download = False
iers.conf.auto_max_age = None

from app.database import get_db  # noqa: E402
from app.enrichment.crossmatch import (  # noqa: E402
    EnrichmentService,
    SimbadAnswer,
    SimbadUnavailable,
)
from app.models.models import (  # noqa: E402
    ClassificationProbability,
    Detection,
    GWEvent,
    Object,
    has_real_score_sql,
    real_score,
    tns_classified,
)
from app.security import limiter  # noqa: E402
from app.utils.constellations import add_constellation  # noqa: E402
from app.utils.observatories import OBSERVATORY_PRESETS  # noqa: E402
from app.utils.simbad_types import simbad_type_description  # noqa: E402
from app.utils.star_names import nearest_named_star  # noqa: E402
from app.validation import validate_classification, validate_oid  # noqa: E402

# MJD epoch (1858-11-17 00:00:00 UTC) — used for MJD↔datetime conversion
# without triggering astropy IERS or UT1 lookups.
_MJD_EPOCH = datetime(1858, 11, 17, tzinfo=timezone.utc)

router = APIRouter(prefix="/api", tags=["alerts"])


@router.get("/alerts/recent")
@limiter.limit("60/minute")
async def get_recent_alerts(
    request: Request,  # Required by slowapi
    classification: Optional[str] = Query(
        None, max_length=20, description="Filter by class (SNIa, SNII, AGN, etc.)"
    ),
    min_probability: float = Query(
        0.5, ge=0.0, le=1.0,
        description="Minimum ALeRCE classifier score. Rows without a score "
                    "(TNS, CHIME/FRB) are never hidden by it.",
    ),
    hours: int = Query(24, ge=1, le=87600),
    limit: int = Query(12, ge=1, le=100),  # Tightened from 500
    offset: int = Query(0, ge=0, le=10000),
    db: AsyncSession = Depends(get_db),
):
    """
    Get recent transient alerts, filtered and sorted by last detection.

    classification_probability is a classifier score only where has_real_score is
    true (ALeRCE rows). min_probability applies to those rows alone.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    # SECURITY: Validate classification against allowlist
    safe_classification = validate_classification(classification)

    base_query = (
        select(Object)
        .where(Object.last_detection >= cutoff)
        .where(or_(
            not_(has_real_score_sql()),
            Object.classification_probability >= min_probability,
        ))
    )

    if safe_classification:
        base_query = base_query.where(Object.classification == safe_classification)

    # Total count for pagination
    count_result = await db.execute(
        select(func.count()).select_from(base_query.subquery())
    )
    total = count_result.scalar() or 0

    # Paginated results
    query = base_query.order_by(desc(Object.last_detection)).limit(limit).offset(offset)
    result = await db.execute(query)
    objects = result.scalars().all()

    return {
        "count": len(objects),
        "total": total,
        "limit": limit,
        "offset": offset,
        "alerts": add_constellation([obj.to_dict() for obj in objects]),
    }


# Sampling step for a night. The dark window, the peak altitude and the
# observable hours are therefore good to about this many minutes.
_VISIBILITY_STEP_MINUTES = 5
_STEPS_PER_HOUR = 60 // _VISIBILITY_STEP_MINUTES
_DARK_SUN_ALTITUDE = -18.0
_MIN_TARGET_ALTITUDE = 30.0


def _night_samples(local_date: date, lon: float, location: EarthLocation):
    """
    Sample the night that starts on local_date at longitude lon.

    The samples run for 24 hours from local mean solar noon, so they hold one
    whole night and never parts of two. "Local" means solar time, not the civil
    time zone, which cannot be derived from coordinates alone. The start is
    rounded down to a whole UTC hour to keep the hourly samples on the hour.

    Returns:
        (UTC datetimes, AltAz frames, Sun altitudes in degrees)
    """
    noon = datetime(
        local_date.year, local_date.month, local_date.day, 12, tzinfo=timezone.utc
    ) - timedelta(hours=lon / 15)
    start = noon.replace(minute=0, second=0, microsecond=0)
    times = [
        start + timedelta(minutes=_VISIBILITY_STEP_MINUTES * i)
        for i in range(24 * _STEPS_PER_HOUR + 1)
    ]
    # scale='utc' avoids the UT1 lookup that would trigger an IERS download
    frames = AltAz(
        obstime=Time([t.replace(tzinfo=None).isoformat() for t in times], scale="utc"),
        location=location,
    )
    # get_sun uses a fast analytical formula, no ephemeris download needed
    return times, frames, get_sun(frames.obstime).transform_to(frames).alt.deg


def _longest_run(flags) -> list[int]:
    """Indices of the longest unbroken run of true values ([] if there is none)."""
    best: list[int] = []
    for value, group in groupby(range(len(flags)), key=lambda i: bool(flags[i])):
        run = list(group)
        if value and len(run) > len(best):
            best = run
    return best


def _compute_visibility(ra: float, dec: float, lat: float, lon: float, elevation: float, date_str: Optional[str]) -> dict:
    """
    Compute one night's visibility for a sky target from an observer location.
    Runs synchronously; call via asyncio.to_thread to avoid blocking.

    With date_str, that is the night starting on that local (solar) date; a date
    that cannot be read raises ValueError.
    Without it, the night in progress, otherwise the next one. A night counts
    as in progress until its darkness ends, or until sunrise at a site where the
    Sun does not reach 18 degrees below the horizon.

    dark_start, dark_end and max_altitude (the peak during darkness) are None
    when the night has no astronomical darkness. observable_hours is then 0.

    Uses only built-in astropy ephemerides (no runtime data downloads).
    """
    location = EarthLocation.from_geodetic(
        lon=lon * u.deg, lat=lat * u.deg, height=elevation * u.m
    )

    local_date = datetime.fromisoformat(date_str).date() if date_str else None

    if local_date is not None:
        times, frames, sun_alts = _night_samples(local_date, lon, location)
    else:
        now = datetime.now(timezone.utc)
        today = (now + timedelta(hours=lon / 15)).date()
        # Before local noon the night that began yesterday may still be going.
        times, frames, sun_alts = _night_samples(today - timedelta(days=1), lon, location)
        night = _longest_run(sun_alts < _DARK_SUN_ALTITUDE) or _longest_run(sun_alts < 0)
        if not night or now > times[night[-1]]:
            times, frames, sun_alts = _night_samples(today, lon, location)

    dark = _longest_run(sun_alts < _DARK_SUN_ALTITUDE)

    target = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs")
    target_alts = target.transform_to(frames).alt.deg

    # Moon: use the built-in low-precision ephemeris so no JPL data is fetched.
    # ephemeris='builtin' is always available; it's accurate to ~1 arcmin.
    moon_sep = None
    try:
        midtime = frames.obstime[dark[len(dark) // 2] if dark else len(times) // 2]
        moon = get_body("moon", midtime, location, ephemeris="builtin")
        # Measured in the Moon's frame, as seen from the site. The other way
        # round astropy gives the Moon's direction from the solar system's centre.
        moon_sep = round(float(moon.separation(target).deg), 1)
    except Exception as exc:
        logger.warning("Moon position calculation failed, omitting: %s", exc)

    # Time above the limit in darkness: steps with both ends inside, so the
    # total never exceeds the dark window.
    up = [i for i in dark if target_alts[i] > _MIN_TARGET_ALTITUDE]
    observable_steps = sum(1 for i, j in zip(up, up[1:]) if j == i + 1)

    hourly_altitudes = [
        {
            "time": times[i].isoformat(),
            "altitude": round(float(target_alts[i]), 2),
            "sun_altitude": round(float(sun_alts[i]), 2),
        }
        for i in range(0, len(times), _STEPS_PER_HOUR)
    ]

    return {
        "hourly_altitudes": hourly_altitudes,
        "dark_start": times[dark[0]].isoformat() if dark else None,
        "dark_end": times[dark[-1]].isoformat() if dark else None,
        "moon_separation": moon_sep,
        # Observable: above 30 degrees in darkness for at least 1 hour in total
        "observable": observable_steps >= _STEPS_PER_HOUR,
        "max_altitude": round(float(max(target_alts[i] for i in dark)), 1) if dark else None,
        "observable_hours": round(observable_steps / _STEPS_PER_HOUR, 1),
    }


@router.get("/alerts/{oid}/visibility")
@limiter.limit("30/minute")
async def get_visibility(
    request: Request,
    oid: str,
    lat: float = Query(..., ge=-90, le=90, description="Observer latitude (degrees N)"),
    lon: float = Query(..., ge=-180, le=180, description="Observer longitude (degrees E)"),
    elevation: float = Query(0.0, ge=-500, le=5000, description="Observer elevation (metres)"),
    date: Optional[str] = Query(
        None,
        description="ISO date (local solar date at the site) on which the night starts. "
                    "Defaults to the night in progress, otherwise the next one.",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Compute one night's visibility for a transient from a given observer location."""
    try:
        oid = validate_oid(oid)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid object ID format")

    if date is not None:
        try:
            datetime.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=422, detail="date must be an ISO date, e.g. 2026-12-22")

    result = await db.execute(select(Object).where(Object.oid == oid))
    obj = result.scalar_one_or_none()
    if not obj:
        raise HTTPException(status_code=404, detail="Object not found")

    # Run astropy computation in a thread to avoid blocking the event loop
    try:
        vis = await asyncio.to_thread(
            _compute_visibility, obj.ra, obj.dec, lat, lon, elevation, date
        )
    except Exception as e:
        logger.error("Visibility computation failed for %s: %s: %s", oid, type(e).__name__, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Visibility computation failed ({type(e).__name__}): {e}",
        )

    return vis


@router.get("/alerts/{oid}")
@limiter.limit("60/minute")
async def get_alert_detail(request: Request, oid: str, db: AsyncSession = Depends(get_db)):
    """Full detail for a single object."""
    # SECURITY: Validate OID format
    try:
        oid = validate_oid(oid)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid object ID format")

    result = await db.execute(select(Object).where(Object.oid == oid))
    obj = result.scalar_one_or_none()

    if not obj:
        raise HTTPException(status_code=404, detail="Object not found")

    det_result = await db.execute(
        select(Detection).where(Detection.oid == oid).order_by(Detection.mjd)
    )
    detections = det_result.scalars().all()

    prob_result = await db.execute(
        select(ClassificationProbability)
        .where(ClassificationProbability.oid == oid)
        .order_by(desc(ClassificationProbability.probability))
    )
    probabilities = prob_result.scalars().all()

    return {
        "object": add_constellation([obj.to_dict()])[0],
        "light_curve": [det.to_dict() for det in detections],
        "probabilities": [
            {
                "class_name": p.class_name,
                "probability": p.probability,
                "classifier": p.classifier_name,
            }
            for p in probabilities
        ],
    }


@router.get("/alerts/conesearch/query")
@limiter.limit("30/minute")  # Spatial queries are heavier, lower limit
async def cone_search(
    request: Request,
    ra: float = Query(..., ge=0, le=360, description="Right Ascension in degrees"),
    dec: float = Query(..., ge=-90, le=90, description="Declination in degrees"),
    radius: float = Query(60, ge=1, le=3600, description="Search radius in arcseconds"),
    db: AsyncSession = Depends(get_db),
):
    """
    Find all objects within a radius of a sky position.

    probability is the ALeRCE classifier score, null for rows without one.
    """
    # SECURITY: Uses parameterized query, safe from SQL injection
    result = await db.execute(
        text("""
            SELECT oid, ra, dec, classification, classification_probability,
                   last_detection, n_detections, cross_match_name, broker_source,
                   ST_Distance(
                       position,
                       ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography
                   ) / 30.87 as distance_arcsec
            FROM objects
            WHERE ST_DWithin(
                position,
                ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography,
                :radius_meters
            )
            ORDER BY distance_arcsec
            LIMIT 100
        """),
        {"ra": ra, "dec": dec, "radius_meters": radius * 30.87},
    )

    rows = result.fetchall()
    return {
        "count": len(rows),
        "center": {"ra": ra, "dec": dec, "radius_arcsec": radius},
        "results": add_constellation([
            {
                "oid": row.oid,
                "ra": row.ra,
                "dec": row.dec,
                "classification": row.classification,
                "probability": real_score(row.broker_source, row.classification_probability),
                "last_detection": row.last_detection.isoformat() if row.last_detection else None,
                "distance_arcsec": round(row.distance_arcsec, 2),
                "cross_match": row.cross_match_name,
            }
            for row in rows
        ]),
    }


@router.get("/stats/summary")
@limiter.limit("30/minute")
async def get_summary_stats(
    request: Request,
    hours: int = Query(24, ge=1, le=87600),
    db: AsyncSession = Depends(get_db),
):
    """Summary statistics for the dashboard."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    class_counts = await db.execute(
        select(Object.classification, func.count(Object.oid))
        .where(Object.last_detection >= cutoff)
        .group_by(Object.classification)
        .order_by(desc(func.count(Object.oid)))
    )

    total = await db.execute(
        select(func.count(Object.oid)).where(Object.last_detection >= cutoff)
    )

    latest = await db.execute(
        select(Object).order_by(desc(Object.last_detection)).limit(1)
    )
    latest_obj = latest.scalar_one_or_none()

    return {
        "time_window_hours": hours,
        "total_alerts": total.scalar() or 0,
        "by_classification": {
            row[0]: row[1] for row in class_counts.fetchall() if row[0]
        },
        "latest_alert": latest_obj.to_dict() if latest_obj else None,
    }


@router.get("/observatories")
@limiter.limit("60/minute")
async def list_observatories(request: Request):
    """List built-in observatory presets for visibility planning."""
    return {"observatories": OBSERVATORY_PRESETS}


@router.get("/classifications")
@limiter.limit("30/minute")
async def list_classifications(request: Request, db: AsyncSession = Depends(get_db)):
    """List all classification types present in the database."""
    result = await db.execute(
        select(Object.classification, func.count(Object.oid))
        .where(Object.classification.isnot(None))
        .group_by(Object.classification)
        .order_by(desc(func.count(Object.oid)))
    )

    return {
        "classifications": [
            {"name": row[0], "count": row[1]}
            for row in result.fetchall()
        ]
    }


# ---------------------------------------------------------------------------
# Follow-up planning endpoint
# ---------------------------------------------------------------------------

SIMBAD_UNAVAILABLE_MESSAGE = "SIMBAD unavailable, not checked"
# SIMBAD is searched at least this far out, however small the search radius.
SIMBAD_MIN_RADIUS_ARCSEC = 10.0
DATABASE_MATCH_LIMIT = 50
GW_NOT_COMPARED_NOTE = "happened in the previous 30 days; sky position not compared"


def _mjd_to_datetime(mjd: float) -> datetime:
    """Convert Modified Julian Date to a timezone-aware UTC datetime."""
    return _MJD_EPOCH + timedelta(days=mjd)


def _datetime_to_mjd(dt: datetime) -> float:
    """Convert a UTC datetime to Modified Julian Date."""
    return (dt - _MJD_EPOCH).total_seconds() / 86400.0


def _gw_sky_separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Great-circle separation in degrees between two sky positions."""
    r1, d1 = math.radians(ra1), math.radians(dec1)
    r2, d2 = math.radians(ra2), math.radians(dec2)
    cos_sep = (math.sin(d1) * math.sin(d2) +
               math.cos(d1) * math.cos(d2) * math.cos(r1 - r2))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_sep))))


def _match_gw_events(
    ra: float, dec: float, events: list[GWEvent]
) -> tuple[list[dict], list[dict]]:
    """
    Split GW events from the time window by what is known about their position.

    Returns:
        (coincidences, not_compared). Coincidences are events whose sky region
        was compared with (ra, dec) and contains it. not_compared holds events
        with no usable sky region: they share the time window and nothing else.
        Events compared and found elsewhere on the sky are in neither list.
    """
    coincidences = []
    not_compared = []
    for gw in events:
        props = gw.properties or {}
        ra_center = props.get("ra_center")
        dec_center = props.get("dec_center")
        area_90 = props.get("area_90_deg2")
        summary = {
            "superevent_id": gw.superevent_id,
            "event_time": gw.event_time.isoformat() if gw.event_time else None,
            "far": gw.far,
            "classification": gw.classification or {},
        }

        if ra_center is None or dec_center is None or not area_90:
            not_compared.append({**summary, "note": GW_NOT_COMPARED_NOTE})
            continue

        # Approximate 90% credible region as a disk of equivalent area
        credible_radius_deg = math.sqrt(float(area_90) / math.pi)
        separation_deg = _gw_sky_separation_deg(ra, dec, float(ra_center), float(dec_center))
        if separation_deg <= credible_radius_deg:
            coincidences.append({
                **summary,
                "separation_deg": round(separation_deg, 2),
                "credible_radius_deg": round(credible_radius_deg, 2),
                "localized": True,
            })
    return coincidences, not_compared


@router.get("/ilmt/followup")
@limiter.limit("30/minute")
async def ilmt_followup(
    request: Request,
    ra: float = Query(..., ge=0.0, le=360.0, description="Right Ascension (degrees, J2000)"),
    dec: float = Query(..., ge=-90.0, le=90.0, description="Declination (degrees, J2000)"),
    mjd: float = Query(..., ge=40000.0, le=80000.0, description="Modified Julian Date of ILMT observation"),
    radius_arcsec: float = Query(5.0, ge=0.5, le=300.0, description="Cone-search radius in arcseconds"),
    observatory_key: str = Query(
        "devasthal", max_length=50,
        description="Observatory preset key from /api/observatories. "
                    "Pass 'custom' and supply obs_lat/obs_lon/obs_elevation for a custom location. "
                    "Defaults to 'devasthal' (ARIES/ILMT).",
    ),
    obs_lat: Optional[float] = Query(None, ge=-90.0, le=90.0, description="Custom observer latitude (degrees N)"),
    obs_lon: Optional[float] = Query(None, ge=-180.0, le=180.0, description="Custom observer longitude (degrees E)"),
    obs_elevation: float = Query(0.0, ge=-500.0, le=5000.0, description="Custom observer elevation (metres)"),
    db: AsyncSession = Depends(get_db),
):
    """
    Facts about a sky position for follow-up planning. No verdict is given.

    database_matches: objects stored in Rubin Scout's database within the search
    radius, from TNS and ALeRCE. It is a limited selection: ZTF is not queried,
    and the live Fink alerts are not searched. CHIME/FRB bursts are left out
    because their positions are only known to arcminutes. Only the nearest 50 are
    listed; database_matches_truncated is true when there are more. broker_source
    says where each row came from; alerce_url is null for rows not from ALeRCE.
    tns_classified says whether TNS gives a type (null for other sources).
    classification_probability is a placeholder, not a score, unless
    has_real_score is true.
    pre_existing and new_activity only compare the stored first and last
    detection dates with mjd. False does not mean the source was quiet.

    simbad_status is "match", "no_match" or "unavailable". When no SIMBAD host
    answers, simbad is null, simbad_status is "unavailable" and simbad_message
    says it was not checked. simbad_radius_arcsec is the radius searched, which is
    at least 10 even when radius_arcsec is smaller. simbad_host is the host that answered. type is
    SIMBAD's own code, null when it gives none; type_description is SIMBAD's
    wording for it, null for a code not in the stored table.

    iau_star is the nearest star with an IAU name within simbad_radius_arcsec, or
    null. It comes from a stored list of 451 stars (names approved up to
    2022-04-04, J2000 positions without proper motion), not from SIMBAD, so it
    is filled in even when simbad_status is "unavailable" and never changes it.

    gw_coincidence lists only events whose sky region was compared with this
    position and contains it. gw_not_compared lists events in the same time
    window that have no sky position to compare. Events GWOSC no longer serves
    (retired_at set) are in neither. Both lists are newest first. No ingested GW event carries a sky position
    yet.

    visibility covers the night in progress at the observatory, otherwise the
    next one. It depends on when the request is made, not on mjd.

    The observatory defaults to Devasthal (ARIES/ILMT). Pass observatory_key
    to use a different preset from /api/observatories, or observatory_key=custom
    together with obs_lat and obs_lon (and optionally obs_elevation) for a
    custom site. Anything else is a 422.
    """
    query_dt = _mjd_to_datetime(mjd)
    radius_meters = radius_arcsec * 30.87  # 1 arcsec ≈ 30.87 m on the geoid

    # Resolve the observatory for visibility computation.
    if observatory_key == "custom":
        if obs_lat is None or obs_lon is None:
            raise HTTPException(
                status_code=422,
                detail="observatory_key=custom needs both obs_lat and obs_lon",
            )
        vis_lat, vis_lon, vis_elevation = obs_lat, obs_lon, obs_elevation
        vis_observatory_name = "Custom location"
    elif observatory_key in OBSERVATORY_PRESETS:
        _obs = OBSERVATORY_PRESETS[observatory_key]
        vis_lat, vis_lon, vis_elevation = _obs["lat"], _obs["lon"], _obs["elevation_m"]
        vis_observatory_name = _obs["name"]
    else:
        raise HTTPException(
            status_code=422,
            detail="Unknown observatory_key. Use 'custom' or one of: "
                   + ", ".join(OBSERVATORY_PRESETS),
        )

    # ------------------------------------------------------------------
    # 1. Cone search of our own objects table (ZTF itself is not queried)
    # ------------------------------------------------------------------
    match_result = await db.execute(
        text("""
            SELECT oid, ra, dec, classification, classification_probability,
                   sub_classification, classifier_name,
                   first_detection, last_detection, n_detections, broker_source,
                   ST_Distance(
                       position,
                       ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography
                   ) / 30.87 AS distance_arcsec
            FROM objects
            WHERE ST_DWithin(
                position,
                ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography,
                :radius_meters
            )
            AND LOWER(COALESCE(broker_source, '')) <> 'chimefrb'
            ORDER BY distance_arcsec
            LIMIT :row_limit
        """),
        {
            "ra": ra, "dec": dec, "radius_meters": radius_meters,
            "row_limit": DATABASE_MATCH_LIMIT + 1,  # one extra shows there are more
        },
    )

    database_matches = []
    rows = match_result.fetchall()
    for row in rows[:DATABASE_MATCH_LIMIT]:
        # The stored spelling varies by writer ("alerce", "ALeRCE").
        source = (row.broker_source or "").lower()
        first_det_mjd = _datetime_to_mjd(row.first_detection) if row.first_detection else None
        last_det_mjd = _datetime_to_mjd(row.last_detection) if row.last_detection else None
        pre_existing = (first_det_mjd is not None) and (first_det_mjd < mjd)
        new_activity = (last_det_mjd is not None) and (last_det_mjd > mjd)
        oid = row.oid
        database_matches.append({
            "oid": oid,
            "ra": row.ra,
            "dec": row.dec,
            "distance_arcsec": round(row.distance_arcsec, 2),
            "classification": row.classification,
            "classification_probability": row.classification_probability,
            "has_real_score": (
                real_score(row.broker_source, row.classification_probability) is not None
            ),
            "sub_classification": row.sub_classification,
            "tns_classified": tns_classified(
                row.broker_source, row.classification,
                row.sub_classification, row.classifier_name,
            ),
            "first_detection": row.first_detection.isoformat() if row.first_detection else None,
            "last_detection": row.last_detection.isoformat() if row.last_detection else None,
            "n_detections": row.n_detections,
            "pre_existing": pre_existing,
            "new_activity": new_activity,
            "broker_source": row.broker_source,
            "alerce_url": f"https://alerce.online/object/{oid}" if source == "alerce" else None,
        })

    # ------------------------------------------------------------------
    # 2 & 4. SIMBAD cross-match + visibility — run concurrently
    # ------------------------------------------------------------------
    simbad_radius = max(radius_arcsec, SIMBAD_MIN_RADIUS_ARCSEC)

    async def query_simbad() -> Optional[SimbadAnswer]:
        try:
            return await EnrichmentService()._query_simbad(ra, dec, simbad_radius)
        except SimbadUnavailable:
            return None  # each host's failure is already logged

    visibility_task = asyncio.to_thread(
        _compute_visibility,
        ra, dec,
        vis_lat, vis_lon, vis_elevation,
        None,  # the night in progress, otherwise the next
    )

    simbad_answer, vis_full = await asyncio.gather(
        query_simbad(), visibility_task
    )

    simbad = None
    if simbad_answer is None:
        simbad_status = "unavailable"
    elif simbad_answer.match is None:
        simbad_status = "no_match"
    else:
        simbad_status = "match"
        simbad = {
            "name": simbad_answer.match["name"],
            "type": simbad_answer.match["otype"],
            "type_description": simbad_type_description(simbad_answer.match["otype"]),
            "distance_arcsec": simbad_answer.match["distance_arcsec"],
        }

    # Strip the verbose hourly array from visibility — callers only need the summary
    visibility = {
        "observatory_name": vis_observatory_name,
        "observable": vis_full.get("observable"),
        "max_altitude": vis_full.get("max_altitude"),
        "dark_start": vis_full.get("dark_start"),
        "dark_end": vis_full.get("dark_end"),
        "moon_separation": vis_full.get("moon_separation"),
        "observable_hours": vis_full.get("observable_hours"),
    }

    # ------------------------------------------------------------------
    # 3. GW events within 30 days before the query epoch
    # ------------------------------------------------------------------
    gw_window_start = query_dt - timedelta(days=30)
    gw_result = await db.execute(
        select(GWEvent).where(
            GWEvent.event_time >= gw_window_start,
            GWEvent.event_time <= query_dt,
            GWEvent.retired_at.is_(None),  # GWOSC no longer serves these
        ).order_by(GWEvent.event_time.desc())
    )
    gw_coincidence, gw_not_compared = _match_gw_events(ra, dec, gw_result.scalars().all())

    return {
        "query": {
            "ra": ra,
            "dec": dec,
            "mjd": mjd,
            "radius_arcsec": radius_arcsec,
        },
        "database_matches": add_constellation(database_matches),
        "database_matches_truncated": len(rows) > DATABASE_MATCH_LIMIT,
        "simbad": simbad,
        "simbad_status": simbad_status,
        "simbad_message": None if simbad_answer else SIMBAD_UNAVAILABLE_MESSAGE,
        "simbad_host": simbad_answer.host if simbad_answer else None,
        "simbad_radius_arcsec": simbad_radius,
        "iau_star": nearest_named_star(ra, dec, simbad_radius),
        "gw_coincidence": gw_coincidence,
        "gw_not_compared": gw_not_compared,
        "visibility": visibility,
    }
