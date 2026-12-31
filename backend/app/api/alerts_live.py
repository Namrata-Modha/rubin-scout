"""
Live alert stream endpoints — backed by the alerts_live table.

Routes:
  GET /api/alerts/live                       Paginated live alerts with optional classification filter
  GET /api/alerts/live/classifications       Distinct classification values + row counts
  GET /api/alerts/live/status                Per active source: last ingested, last checked, 24h count
  GET /api/live-alerts/live/{external_id}    Single alert detail with parsed raw_payload fields

For Rubin alerts only, fetched on demand from Fink or CDS and never stored:
  GET /api/live-alerts/live/{external_id}/images/{kind}  Rubin's science, template or difference image
  GET /api/live-alerts/live/{external_id}/sky            Star field around it, from an older sky survey
  GET /api/live-alerts/live/{external_id}/history        Brightness history that can be compared fairly
"""

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Literal, NamedTuple, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.enrichment import rubin_lookups
from app.models.models import AlertLive, AlertSource, IngestionLog
from app.security import limiter
from app.utils.alert_payload import is_absent_xm_string
from app.utils.constellations import add_constellation, constellation_of

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/alerts", tags=["live-alerts"])
detail_router = APIRouter(prefix="/api/live-alerts", tags=["live-alerts"])


@router.get("/live")
@limiter.limit("60/minute")
async def get_live_alerts(
    request: Request,
    limit: int = Query(50, ge=1, le=200, description="Rows per page"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    classification: Optional[str] = Query(None, description="Filter by Fink classification label"),
    alert_type: Optional[str] = Query(
        None,
        description="Filter by survey/pipeline, e.g. ztf_fink or lsst_fink",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Return paginated rows from alerts_live, most recently detected first.

    `alert_type` filters server-side (same pattern as GW's `significance`
    query param) rather than client-side, so pagination totals stay correct
    when combined with `classification` -- ZTF and LSST/Rubin alerts share
    this table but use two incompatible classification vocabularies (see
    lsst_service.py's module docstring), so a caller narrowing to one survey
    needs the count/offset to reflect that survey alone, not the full table.
    """
    stmt = select(AlertLive).order_by(AlertLive.detected_at.desc())
    count_stmt = select(func.count()).select_from(AlertLive)

    if classification:
        stmt = stmt.where(AlertLive.classification == classification)
        count_stmt = count_stmt.where(AlertLive.classification == classification)

    if alert_type:
        stmt = stmt.where(AlertLive.alert_type == alert_type)
        count_stmt = count_stmt.where(AlertLive.alert_type == alert_type)

    stmt = stmt.limit(limit).offset(offset)

    total_result = await db.execute(count_stmt)
    total = total_result.scalar_one()

    result = await db.execute(stmt)
    rows = result.scalars().all()

    alerts = add_constellation([
        {
            "id": row.id,
            "external_id": row.external_id,
            "ra": row.ra,
            "dec": row.dec,
            "alert_type": row.alert_type,
            "classification": row.classification,
            "classification_score": row.classification_score,
            "jd": row.jd,
            "detected_at": row.detected_at.isoformat() if row.detected_at else None,
            "ingested_at": row.ingested_at.isoformat() if row.ingested_at else None,
            "oid": row.oid,
        }
        for row in rows
    ])

    return {"alerts": alerts, "total": total, "limit": limit, "offset": offset}


@router.get("/live/classifications")
@limiter.limit("60/minute")
async def get_live_classifications(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Return distinct (alert_type, classification) pairs in alerts_live with
    row counts.

    Grouped by alert_type as well as classification: ZTF and LSST/Rubin
    alerts share this column but use two incompatible vocabularies (Fink's
    fixed ZTF class strings vs. LSST's matched tag names -- see
    lsst_service.py's module docstring). Without alert_type in each row, a
    caller has no way to tell the two apart other than pattern-matching the
    label text itself, which duplicates backend knowledge in the frontend.
    """
    stmt = (
        select(
            AlertLive.alert_type,
            AlertLive.classification,
            func.count().label("count"),
        )
        .where(AlertLive.classification.isnot(None))
        .group_by(AlertLive.alert_type, AlertLive.classification)
        .order_by(func.count().desc())
    )
    result = await db.execute(stmt)
    rows = result.all()

    classifications = [
        {
            "classification": row.classification,
            "alert_type": row.alert_type,
            "count": row.count,
        }
        for row in rows
    ]
    return {"classifications": classifications, "total": sum(r["count"] for r in classifications)}


def _utc_iso(value: datetime | None) -> str | None:
    """ISO 8601 string in UTC, or None. A naive value is taken to be UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


@router.get("/live/status")
@limiter.limit("60/minute")
async def get_live_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Per active source: when its newest alert was ingested, when its feed
    was last checked, and how many alerts arrived in the last 24 hours.

    ``last_checked_at`` is the latest ``completed_at`` among ingestion_log
    rows with status ``completed`` for that source (ingestion_log.source uses
    the same names as alert_sources.name). Partial, failed, running,
    paused and waiting runs do not count as a check. It is what separates a quiet feed from an
    ingestion that has stopped: ``last_ingested_at`` only moves when a row
    is stored.

    For Rubin a check covers observations up to about 45 minutes before it ran
    (lsst_service.SETTLE_DELAY), not up to the time shown.

    Lets a visitor tell a quiet stream from a broken site -- Rubin sends
    alerts only while it is observing, so days can pass with none. Sources
    come from alert_sources (``fink_ztf``, ``fink_lsst``), not from the
    alert_type strings on alerts_live rows. A source with no rows is still
    listed, with ``last_ingested_at`` null and a count of 0.

    One grouped query. There is no index on ingested_at, so Postgres scans
    alerts_live once; at tens of thousands of rows that is a few
    milliseconds. Revisit if the table grows by orders of magnitude.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    last_checked = (
        select(func.max(IngestionLog.completed_at))
        .where(
            IngestionLog.source == AlertSource.name,
            IngestionLog.status == "completed",
        )
        .correlate(AlertSource)
        .scalar_subquery()
    )
    stmt = (
        select(
            AlertSource.name,
            func.max(AlertLive.ingested_at).label("last_ingested_at"),
            last_checked.label("last_checked_at"),
            func.count(AlertLive.id)
            .filter(AlertLive.ingested_at >= cutoff)
            .label("alerts_last_24h"),
        )
        .select_from(AlertSource)
        .outerjoin(AlertLive, AlertLive.source_id == AlertSource.id)
        .where(AlertSource.is_active.is_(True))
        .group_by(AlertSource.name)
        .order_by(AlertSource.name)
    )
    result = await db.execute(stmt)

    return {
        "sources": [
            {
                "source": row.name,
                "last_ingested_at": _utc_iso(row.last_ingested_at),
                "last_checked_at": _utc_iso(row.last_checked_at),
                "alerts_last_24h": row.alerts_last_24h,
            }
            for row in result.all()
        ]
    }


# ---------------------------------------------------------------------------
# Detail endpoint — separate router so the URL is /api/live-alerts/live/{id}
# ---------------------------------------------------------------------------

# LSST calibrates flux in nanojansky, which fixes the AB zeropoint at 31.4:
#     AB mag = 31.4 - 2.5 * log10(flux / nJy)
# That is what lets an LSST alert be described in the same "lower number =
# brighter" terms the ZTF pages already use, instead of inventing a second
# brightness vocabulary for the same platform.
_LSST_AB_ZEROPOINT = 31.4

# Fink writes -1.0 into a classifier score it did not run, so a negative
# score means "not scored", not "scored zero". Those are omitted rather than
# rendered as a 0% bar.
_NOT_SCORED = -1.0


def _flux_to_ab_magnitude(flux_njy: float | None) -> float | None:
    """AB magnitude for a positive nanojansky flux, else None.

    Difference-image flux is routinely NEGATIVE -- the source is fainter than
    the template -- and a negative flux has no magnitude at all. Returning
    None rather than letting log10 produce NaN is what keeps the caller
    honest about that.
    """
    if flux_njy is None or flux_njy <= 0:
        return None
    return _LSST_AB_ZEROPOINT - 2.5 * math.log10(flux_njy)


def _lsst_band_label(band: str | None) -> str | None:
    """Human label for an LSST filter letter."""
    return {
        "u": "u (ultraviolet)", "g": "g (green)", "r": "r (red)",
        "i": "i (near-infrared)", "z": "z (infrared)", "y": "y (infrared)",
    }.get(band, band)


def _snr_explanation(snr: float | None) -> str | None:
    """Plain-English reading of a signal-to-noise ratio.

    It only says how far the signal is above random noise. A flaw in an image can
    score high too, so none of these may say that the detection is real.
    """
    if snr is None:
        return None
    if snr >= 20:
        return "Far above random noise."
    if snr >= 10:
        return "Well above random noise."
    if snr >= 5:
        return "Above random noise, and above the usual reporting threshold."
    return "Close to random noise, so treat it with caution."


def _format_xm_value(value, key: str, unit: str | None = None) -> str | None:
    """Display string for one f:xm_* value, or None when it is absent."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        if is_absent_xm_string(value):
            return None
        text = value.strip()
    elif isinstance(value, (int, float)):
        if value != value:  # NaN
            return None
        if key.endswith("_dist"):
            text = f"{value:.1f}"
        elif float(value).is_integer():
            text = str(int(value))
        else:
            text = f"{value:.6g}"
    else:
        return None
    # HyperLEDA ids arrive as float-formatted strings like "1129384.0".
    if key == "mangrove_hyperleda" and text.endswith(".0"):
        text = text[:-2]
    return f"{text} {unit}" if unit else text


def _extract_lsst_fields(p: dict) -> dict:
    """Semantic fields for one Rubin/LSST alert.

    Returns names the page can render directly -- brightness.magnitude,
    quality.reliability -- never raw Fink keys, so the flux conversion and
    the not-scored rules live here once where they are testable rather than
    being re-derived in JSX.

    Sections with no LSST analogue are OMITTED, not emitted empty: the ZTF
    page's kilonova and SLSN bars have no counterpart in this schema, and
    rendering them as permanent dashes is exactly the bug this replaces.
    """
    flux = p.get("r:psfFlux")
    magnitude = _flux_to_ab_magnitude(flux)
    mjd = p.get("r:midpointMjdTai")

    brightness: dict = {
        "flux_njy": flux,
        "flux_err_njy": p.get("r:psfFluxErr"),
        "band": _lsst_band_label(p.get("r:band")),
        "snr": p.get("r:snr"),
        "snr_explanation": _snr_explanation(p.get("r:snr")),
        "magnitude": magnitude,
    }
    if magnitude is not None:
        brightness["trend"] = "brightening"
        brightness["explanation"] = (
            "Brighter than the reference image. Magnitude runs backwards — "
            "a lower number means a brighter source."
        )
    elif flux is not None:
        brightness["trend"] = "fading"
        brightness["explanation"] = (
            "Fading — currently dimmer than the reference image. Rubin "
            "measures the difference between the two, which can be negative, "
            "and a negative difference has no magnitude."
        )

    # Only scores Fink actually ran. clf_cats_score is reported WITHOUT a
    # class label: f:clf_cats_class is a bare integer and this repo has no
    # documented CATS taxonomy to turn it into a name, so inventing one would
    # be worse than omitting it.
    score_defs = [
        ("cats", "f:clf_cats_score", "CATS classifier confidence",
         "Fink's CATS model, trained for Rubin. Its confidence in its own "
         "top class; the class index itself is not published in a form this "
         "platform can name."),
        ("snn_sn_vs_others", "f:clf_snnSnVsOthers_score",
         "SuperNNova: supernova vs other",
         "The same SuperNNova family used on ZTF. How likely this is a "
         "supernova rather than something else."),
        ("early_snia", "f:clf_earlySNIa_score", "Early Type Ia",
         "How likely this is a Type Ia caught early."),
    ]
    scores = []
    for key, field, label, hint in score_defs:
        value = p.get(field)
        if value is None or value <= _NOT_SCORED:
            continue
        scores.append({"key": key, "label": label, "hint": hint, "value": value})

    # Cross-match is a set of per-catalog f:xm_* fields, nothing like ZTF's
    # single d:cdsxmatch string. Only populated ones are returned, each
    # already formatted for display. Key names are the real ones from
    # production lsst_fink payloads (note f:xm_vsx_Type is capitalised).
    # f:xm_gaiadr3_VarFlag is deliberately absent: it is the constant "0" on
    # every row, a default rather than a measurement. So is
    # f:xm_mangrove_ang_dist: its unit is unconfirmed, and a bare number tells
    # a reader nothing.
    xm_defs = [
        ("simbad_otype", "f:xm_simbad_otype", "SIMBAD type", None),
        ("tns_name", "f:xm_tns_fullname", "TNS name", None),
        ("tns_type", "f:xm_tns_type", "TNS type", None),
        ("tns_redshift", "f:xm_tns_redshift", "TNS redshift", None),
        ("gaia_name", "f:xm_gaiadr3_DR3Name", "Gaia DR3 source", None),
        ("gaia_parallax", "f:xm_gaiadr3_Plx", "Gaia parallax", "mas"),
        ("legacy_zphot", "f:xm_legacydr8_zphot", "Legacy Survey photo-z", None),
        ("legacy_pstar", "f:xm_legacydr8_pstar", "Legacy Survey star probability", None),
        ("vsx_type", "f:xm_vsx_Type", "AAVSO VSX type", None),
        ("gcvs_type", "f:xm_gcvs_type", "GCVS type", None),
        ("spicy_class", "f:xm_spicy_class", "SPICY class", None),
        ("x3hsp_type", "f:xm_x3hsp_type", "3HSP source", None),
        ("x4lac_type", "f:xm_x4lac_type", "4LAC source", None),
        ("mangrove_2mass", "f:xm_mangrove_2MASS_name", "Host galaxy (2MASS)", None),
        ("mangrove_hyperleda", "f:xm_mangrove_HyperLEDA_name", "Host galaxy (HyperLEDA)", None),
        ("mangrove_lum_dist", "f:xm_mangrove_lum_dist", "Host luminosity distance", "Mpc"),
    ]
    crossmatch = []
    for key, field, label, unit in xm_defs:
        value = _format_xm_value(p.get(field), key, unit)
        if value is not None:
            crossmatch.append({"key": key, "label": label, "value": value})

    fields: dict = {
        "survey": "lsst_fink",
        "object_id": str(p["r:diaObjectId"]) if p.get("r:diaObjectId") else None,
        "coords": {
            "ra": p.get("r:ra"),
            "dec": p.get("r:dec"),
            # LSST carries no JD; this is the exact MJD identity, not an
            # approximation.
            "jd": (mjd + 2400000.5) if mjd is not None else None,
            "mjd": mjd,
        },
        "brightness": brightness,
    }

    reliability = p.get("r:reliability")
    if reliability is not None:
        fields["quality"] = {
            "reliability": reliability,
            "reliability_version": p.get("r:reliabilityVersion"),
            "hint": (
                "Rubin's own real-vs-artefact score. A different algorithm "
                "and scale from ZTF's Real/Bogus, so it is deliberately not "
                "given a verdict label."
            ),
        }
    if scores:
        fields["classifier_scores"] = scores
    if crossmatch:
        fields["crossmatch"] = crossmatch
    return fields


def _extract_ztf_fields(p: dict) -> dict:
    """Pull the documented Fink/ZTF fields out of raw_payload into a typed dict.

    All fields are optional — the payload shape can vary between Fink classes
    and schema revisions, so every access uses .get() with a None default.
    """
    return {
        "survey": "ztf_fink",
        "coords": {
            "ra":  p.get("i:ra"),
            "dec": p.get("i:dec"),
            "jd":  p.get("i:jd"),
        },
        "photometry": {
            "magpsf":     p.get("i:magpsf"),
            "sigmapsf":   p.get("i:sigmapsf"),
            "magzpsci":   p.get("i:magzpsci"),
            "diffmaglim":  p.get("i:diffmaglim"),
            "rb":          p.get("i:rb"),
            "drb":         p.get("i:drb"),
        },
        "classification_scores": {
            "snn_sn_vs_all":    p.get("d:snn_sn_vs_all"),
            "snn_snia_vs_nonia": p.get("d:snn_snia_vs_nonia"),
            "rf_kn_vs_nonkn":   p.get("d:rf_kn_vs_nonkn"),
            "slsn_score":       p.get("d:slsn_score"),
        },
        "context": {
            "constellation": p.get("v:constellation"),
            "firstdate":     p.get("v:firstdate"),
            "lastdate":      p.get("v:lastdate"),
            "lapse":         p.get("v:lapse"),
            "classification": p.get("v:classification"),
        },
        "crossmatch": {
            "cdsxmatch":               p.get("d:cdsxmatch"),
            "tns":                     p.get("d:tns") or None,
            "vsx":                     p.get("d:vsx") or None,
            "mangrove_2MASS_name":     p.get("d:mangrove_2MASS_name") or None,
            "mangrove_HyperLEDA_name": p.get("d:mangrove_HyperLEDA_name") or None,
            "mangrove_lum_dist":       p.get("d:mangrove_lum_dist"),
        },
        "host": {
            "classtar":  p.get("i:classtar"),
            "distnr":    p.get("i:distnr"),
            "magnr":     p.get("i:magnr"),
            "ndethist":  p.get("i:ndethist"),
            "nmtchps":   p.get("i:nmtchps"),
        },
        "object_id": p.get("i:objectId"),
    }


def _extract_payload_fields(payload: dict, alert_type: str | None = None) -> dict:
    """Parse one alert's raw_payload into fields the detail page can render.

    Dispatches on `alert_type` because ZTF and Rubin/LSST share this table
    but not their schema: flux photometry instead of magnitudes,
    r:reliability instead of d:drb, per-catalog f:xm_* fields instead of a
    single d:cdsxmatch. One layout with per-field conditionals would leave
    most of an LSST page permanently blank, so each survey gets its own
    extraction and its own body.

    Anything that is not an LSST alert is parsed as ZTF, preserving the
    behaviour every existing caller already depends on.

    Only the fields listed in app/utils/alert_payload.py are stored, so a field
    must be added there before it can be read here.
    """
    p = payload or {}
    if alert_type == "lsst_fink":
        return _extract_lsst_fields(p)
    return _extract_ztf_fields(p)


@detail_router.get("/live/{external_id}")
@limiter.limit("60/minute")
async def get_live_alert_detail(
    external_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Fetch a single alerts_live row and return parsed raw_payload fields."""
    result = await db.execute(
        select(AlertLive).where(AlertLive.external_id == external_id)
    )
    row = result.scalar_one_or_none()

    if row is None:
        raise HTTPException(status_code=404, detail=f"Live alert {external_id!r} not found")

    payload_fields = _extract_payload_fields(row.raw_payload or {}, row.alert_type)

    # The same position the list uses (the row's), so both pages name the same
    # constellation; the alert's own payload position only fills a gap. Fink's own
    # ``context.constellation`` stays in the response but is not what the site shows.
    coords = payload_fields.get("coords") or {}
    constellation = constellation_of(
        row.ra if row.ra is not None else coords.get("ra"),
        row.dec if row.dec is not None else coords.get("dec"),
    )

    return {
        "id": row.id,
        "external_id": row.external_id,
        "ra": row.ra,
        "dec": row.dec,
        "constellation": constellation,
        "alert_type": row.alert_type,
        "classification": row.classification,
        "classification_score": row.classification_score,
        "jd": row.jd,
        "detected_at": row.detected_at.isoformat() if row.detected_at else None,
        "ingested_at": row.ingested_at.isoformat() if row.ingested_at else None,
        "oid": row.oid,
        **payload_fields,
    }


# ---------------------------------------------------------------------------
# Rubin images, star field and history: read from outside services on demand
# ---------------------------------------------------------------------------

# One page view asks for three images, one star field and one history, so these
# limits all allow 60 alert pages a minute for one address, as many as the detail
# route does. They are never what stops a visitor first.
IMAGES_LIMIT = "180/minute"
SKY_LIMIT = "60/minute"
HISTORY_LIMIT = "60/minute"

_NO_STORE = {"Cache-Control": "no-store"}


class _RubinAlert(NamedTuple):
    source_id: str
    object_id: str | None
    ra: float | None
    dec: float | None


async def _load_rubin_alert(external_id: str, db: AsyncSession) -> _RubinAlert:
    """The stored IDs and position of a Rubin alert, or 404. ZTF alerts are 404.

    Closes the session before returning, so its connection goes back to the pool
    and is not held while an outside service answers.
    """
    row = (
        await db.execute(
            select(
                AlertLive.external_id,
                AlertLive.raw_payload["r:diaObjectId"].astext.label("object_id"),
                AlertLive.ra,
                AlertLive.dec,
            ).where(
                AlertLive.external_id == external_id,
                AlertLive.alert_type == "lsst_fink",
            )
        )
    ).one_or_none()
    await db.close()
    if row is None:
        raise HTTPException(404, detail="Rubin alert not found", headers=_NO_STORE)
    return _RubinAlert(row.external_id, row.object_id, row.ra, row.dec)


def _not_available(what: str) -> HTTPException:
    return HTTPException(404, detail=f"No {what} is available for this alert", headers=_NO_STORE)


async def _or_502(lookup: Awaitable, what: str, alert: _RubinAlert):
    """The lookup's result, or a 502 with the reason in our log only."""
    try:
        return await lookup
    except rubin_lookups.UpstreamError as exc:
        logger.warning("Rubin alert %s: %s failed: %s", alert.source_id, what, exc)
        raise HTTPException(
            502, detail=f"The {what} could not be loaded right now", headers=_NO_STORE
        ) from exc


async def _image_response(lookup: Awaitable, what: str, alert: _RubinAlert) -> Response:
    try:
        content, media_type = await _or_502(lookup, what, alert)
    except rubin_lookups.ImageNotAvailable as exc:
        logger.info("Rubin alert %s: no %s: %s", alert.source_id, what, exc)
        raise _not_available(what) from exc
    return Response(
        content, media_type=media_type, headers={"Cache-Control": "public, max-age=86400"}
    )


@detail_router.get("/live/{external_id}/images/{kind}")
@limiter.limit(IMAGES_LIMIT)
async def get_rubin_image(
    external_id: str,
    kind: Literal["science", "template", "difference"],
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """One of Rubin's own images of the alert: the new photo, the older photo it
    was compared with, or the difference between them."""
    alert = await _load_rubin_alert(external_id, db)
    return await _image_response(
        rubin_lookups.fetch_rubin_image(alert.source_id, kind), f"{kind} image", alert
    )


@detail_router.get("/live/{external_id}/sky")
@limiter.limit(SKY_LIMIT)
async def get_rubin_sky(
    external_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """The stars around the alert in the Digitized Sky Survey, 0.2 degrees wide."""
    alert = await _load_rubin_alert(external_id, db)
    if alert.ra is None or alert.dec is None:
        raise _not_available("sky image")
    return await _image_response(
        rubin_lookups.fetch_sky_image(alert.ra, alert.dec), "sky image", alert
    )


@detail_router.get("/live/{external_id}/history")
@limiter.limit(HISTORY_LIMIT)
async def get_rubin_history(
    external_id: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Every sighting of the alert's object that can be compared fairly, and
    whether each filter shows it brightening or fading."""
    alert = await _load_rubin_alert(external_id, db)
    if not alert.object_id:
        raise _not_available("brightness history")
    rows = await _or_502(
        rubin_lookups.fetch_detections(alert.object_id), "brightness history", alert
    )
    response.headers["Cache-Control"] = "public, max-age=900"
    return {"object_id": alert.object_id, **rubin_lookups.build_history(rows)}
