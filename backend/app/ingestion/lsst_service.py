"""
Fink/LSST (Rubin) Live Alert Ingestion Service.

Rubin/LSST alerts are served by a **separate** Fink deployment from the ZTF
one this codebase already ingests (see fink_service.py) — a different
domain, a different endpoint structure, and a materially different alert
schema. This module is deliberately its own service rather than a branch
inside FinkIngestionService, because the two are not a drop-in match:

  Endpoint
    ZTF:  POST https://api.ztf.fink-portal.org/api/v1/latests
          (fixed `class` + `n`, no real date window used by this codebase)
    LSST: GET  https://api.lsst.fink-portal.org/api/v1/tags
          (a genuinely different discovery mechanism — see below — with
          real `startdate`/`stopdate` parameters)

  Classification
    ZTF exposes a single `v:classification` string per alert (SN candidate,
    Kilonova candidate, ...). LSST has no equivalent single-label field.
    Discovery instead happens via "tags" — named, curated alert-selection
    filters — queried with `?tag=<name>`. As of this writing, GET
    /api/v1/tags (no params) lists nine defined tags total, of which SIX
    report "API support": true (genuinely queryable) and three report false
    (documented but not yet queryable) — confirmed live:

      API-supported (6):
        extragalactic_lt20mag_candidate  "rising, bright (mag < 20), and
                                          extragalactic candidates"
        extragalactic_new_candidate      "new (< 5 days first apparition),
                                          bright (mag < 24), potentially
                                          extragalactic with a fading or
                                          rising rate passing the cuts"
        hostless_candidate               "hostless according to ELEPHANT"
        in_tns                           "known counterpart in TNS (AT or
                                          confirmed) at the time of emission
                                          by Rubin"
        most_likely_sn                   "likely to be SN, based on
                                          SuperNNova and CATS classifiers"
        sn_near_galaxy_candidate         "matching in catalogs to a galaxy
                                          and properties consistent with SNe"
      NOT API-supported (3, excluded — no live query path exists):
        extragalactic_svom, remove_unlikely_transients, uniform_sample

    LSST_TAGS below uses FIVE of the six supported tags:
      most_likely_sn, sn_near_galaxy_candidate, in_tns,
      extragalactic_new_candidate, extragalactic_lt20mag_candidate.
    in_tns is included deliberately: TNS cross-matching is already the
    signal this codebase treats as central everywhere else (it drives the
    Dashboard's primary discovery feed via tns_service.py), so excluding it
    here would be inconsistent with no real justification.
    extragalactic_new_candidate and extragalactic_lt20mag_candidate are
    included as broad, general "is this a new/bright extragalactic
    transient" filters — directly analogous in breadth to ZTF's "SN
    candidate" class, and (for the lt20mag tag specifically) a natural fit
    for a follow-up-planning platform, since bright targets are the most
    tractable for spectroscopic follow-up.

    hostless_candidate is the one supported tag deliberately EXCLUDED. Its
    own description selects for the ABSENCE of a cross-matched host galaxy
    (per the ELEPHANT algorithm), whereas host-context is used elsewhere in
    this platform as a positive quality signal, not a selection criterion on
    its own (see sn_near_galaxy_candidate above, and Object.host_galaxy_name/
    host_galaxy_redshift). A "no known host" filter sits outside that
    established pattern and, without additional vetting infrastructure this
    pass does not add, risks surfacing a higher share of image artifacts or
    simply under-catalogued fields as if they were noteworthy hostless
    transients. This can be revisited if there's a specific use case for it.

    There is currently **no Kilonova- or SLSN-equivalent tag** on the LSST
    side under any of the nine — a real, current gap versus ZTF's four
    classes, not an oversight.

  Fields (verified against a real, live LSST alert sample — 135 fields)
    i:objectId          -> r:diaObjectId       (renamed, same concept)
    i:candid             -> r:diaSourceId        (renamed, same concept —
                                                   the natural external_id)
    i:ra / i:dec          -> r:ra / r:dec          (renamed prefix only)
    i:jd                 -> MISSING. Only r:midpointMjdTai (MJD) exists;
                             JD is derived via the exact MJD+2400000.5
                             identity, not approximated.
    v:lastdate            -> MISSING. Derived from r:midpointMjdTai instead.
    i:magpsf / i:sigmapsf -> MISSING. LSST alerts carry FLUX photometry
                             (r:psfFlux, r:scienceFlux, r:apFlux, ...), not
                             magnitudes — a representation change, not a
                             rename. Not converted here (no LSST zeropoint
                             was found in the payload); flux fields are
                             kept as received, in raw_payload only: r:psfFlux
                             and r:psfFluxErr. The others are not stored.
    i:drb                 -> MISSING. Closest analogue is r:reliability
                             (+ r:reliabilityVersion), a different
                             algorithm/scale, not a renamed equivalent.
    v:classification      -> MISSING. Replaced by f:clf_cats_class (numeric)
                             + f:clf_cats_score, from Fink's newer "CATS"
                             classifier — a different classification system,
                             not a renamed field.
    d:snn_sn_vs_all       -> f:clf_snnSnVsOthers_score (same underlying
                             SuperNNova model, renamed field)
    d:snn_snia_vs_nonia   -> MISSING (not present in the sampled payload)
    d:rf_kn_vs_nonkn      -> MISSING (no kilonova-specific score exists)
    d:slsn_score          -> MISSING (no SLSN-specific score exists)
    d:cdsxmatch           -> replaced by a much richer, differently-shaped
                             set of per-catalog f:xm_* fields (Gaia DR3, Legacy
                             Survey DR8, Mangrove, SIMBAD, SPICY, TNS, VSX,
                             3HSP, 4LAC) — not parsed individually here.
                             raw_payload keeps the ones the site shows.

    Stored: only the fields in app/utils/alert_payload.py (31 of about 140).
    The rest of the alert is not kept.

  Volume (confirmed via GET /api/v1/statistics against real, live data)
    132 real nights on record, from 2025-10-25 (commissioning, 414 alerts)
    through 2026-07-14 (744,559 alerts in one night, the night before a
    documented weather-emergency summit evacuation — see below). Nightly
    volume during steady-state full-survey operation (since 2026-06-29)
    ranges roughly 19,000-745,000 alerts/night — 100-2000x a typical ZTF
    night. A fixed `n=100` (or even n=2000) single-shot fetch, the approach
    fink_service.py uses for ZTF, would silently drop the overwhelming
    majority of a single LSST night. This service instead pages through a
    real date window (see _fetch_tag_window), advancing a cursor from the
    last successful run rather than fetching a fixed count.

  Pagination ordering (confirmed empirically, not assumed — see below)
    The API returns alerts in DESCENDING order by r:midpointMjdTai (newest
    first). Confirmed live: a 500-record fetch for most_likely_sn over a
    real 2026-07-14 window showed the response's distinct timestamps were
    monotonically decreasing across its full length, and the very first
    record's timestamp matched the query's stopdate side while the last
    matched its startdate side. Pagination therefore walks BACKWARD:
    `startdate` stays fixed at the true window start; `stopdate` shrinks to
    PAGE_OVERLAP after the oldest timestamp seen in each page, so each page
    starts by returning again the exposure the previous one ended in.

    That overlap is required. `stopdate` is exclusive (confirmed live
    2027-01-01), so using the oldest timestamp itself leaves out the rest of
    an exposure that a page split. Until 2027-01-01 this service did that, and
    lost those alerts while reporting the window as drained.

    A single visit can also produce many alerts sharing one identical
    midpointMjdTai, with no finer secondary sort key available to resume
    partway through them. If they are more than a page, the overlap alone
    cannot get past them: a full page sharing one timestamp
    triggers a targeted recovery fetch (_fetch_cluster) rather
    than an immediate give-up; only if that also can't confirm the
    cluster's true size does the tag fall back to NOT exhausted. GET with
    query-string parameters was confirmed to return actual alert records
    (not the tag-name/description catalog a bare, param-less GET returns)
    — the calling convention itself is correct. Full investigation and
    real numbers: docs/lsst-ingestion-recovery.md.

  Bounded retries, cluster recovery, and stall visibility
    Three related fixes, verified against real Fink LSST data: (1)
    MAX_WINDOW_SPAN bounds how much time a single cycle's window can span,
    fixing a bug where a stalled retry's window grew wider every cycle
    instead of staying identical; (2) _fetch_cluster recovers a
    same-timestamp cluster the normal page size couldn't confirm was
    drained, instead of stalling on it forever; (3) check_stall() surfaces
    a genuine stall through GET /api/ingest/lsst/status rather than only
    log lines -- kept separate from /api/health/ping's pure process
    liveness, since a stalled ingestion cursor is not a reason to restart
    the process. Full investigation, real cluster/volume numbers, and the
    still-open scheduler interval decision: docs/lsst-ingestion-recovery.md.

  Delay between observation and storage
    Fink receives an alert some minutes after it was observed, but the
    window filters on observation time. A window ending at "now" therefore
    asked for alerts that had not arrived, then moved past them for good:
    on one measured night more than half were lost. Every window now ends
    SETTLE_DELAY in the past, so an alert is stored about 45 to 60 minutes
    after it was observed, at the earliest. AN ALERT THAT REACHES FINK
    LATER THAN SETTLE_DELAY IS STILL MISSED. Evidence and its limits:
    docs/lsst-ingestion-recovery.md.

  Current operational status (2026-12-29)
    Rubin is delivering alerts. The summit was evacuated for a storm on
    2026-07-14, and production stored its first LSST row on
    2026-10-30. Alerts exist only while Rubin is observing, so a run that
    finds none is normal.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from astropy.time import Time
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings
from app.models.models import AlertLive, AlertSource, IngestionLog
from app.utils.alert_payload import LSST_KEPT_KEYS, trim_payload

logger = logging.getLogger(__name__)
settings = get_settings()

# --------------------------------------------------------------------------- #
# Constants                                                                    #
# --------------------------------------------------------------------------- #

LSST_API_URL = "https://api.lsst.fink-portal.org/api/v1/tags"

# Five of the six API-supported tags (confirmed live via GET /api/v1/tags) —
# see module docstring's "Classification" section for the full nine-tag
# breakdown and the specific reasoning for including in_tns,
# extragalactic_new_candidate, and extragalactic_lt20mag_candidate, and for
# excluding hostless_candidate despite it also being API-supported. No
# Kilonova- or SLSN-equivalent tag currently exists under any of the nine.
LSST_TAGS = [
    "most_likely_sn",
    "sn_near_galaxy_candidate",
    "in_tns",
    "extragalactic_new_candidate",
    "extragalactic_lt20mag_candidate",
]

# Per-page fetch size within a date window. Deliberately NOT the sole bound
# on how much a cycle can ingest — see _fetch_tag_window, which pages past
# this repeatedly within the window rather than truncating at one page.
PAGE_SIZE = 500

# How far each page's stopdate reaches back over the exposure the previous page
# ended in. All alerts of one exposure share a timestamp and Fink's stopdate is
# exclusive, so without this the rest of an exposure split by a page is never
# returned. Must stay well below the time between exposures (never seen under
# 5s): exposures closer together than this can stop paging, see _fetch_tag_window.
PAGE_OVERLAP = timedelta(seconds=1)

# Fink's startdate and stopdate are not exact to the microsecond, so a date that
# must fall before an exposure is set this much before it. Measured on
# most_likely_sn, 2026-07-14, 20 exposures of 500 or more alerts: with a stopdate
# 1 microsecond before the exposure, Fink still returned 3 of the 20; with 10
# microseconds to 5 milliseconds, none. Must stay far below the time between
# exposures (37 seconds at the closest on that night), or it would skip one.
FINK_DATE_MARGIN = timedelta(milliseconds=1)

# Safety bound on pages fetched per tag per cycle. If hit, the run logs a
# warning, does NOT advance its ingestion cursor, and the next cycle retries the
# identical window -- so a window that always needs more pages than this would
# never complete.
#
# Because of PAGE_OVERLAP a page may move on by only one exposure, so the limit
# has to cover the exposures in a window, not its alerts / PAGE_SIZE. Exposures
# are about 37s apart, so MAX_WINDOW_SPAN (30 min) holds about 49. The old
# limit of 20 was too low: on the busiest known night such a window needs up to
# 25 pages.
# Evidence: docs/lsst-ingestion-recovery.md.
MAX_PAGES_PER_TAG = 60

# On the very first run (no prior completed IngestionLog row for this
# source), start the window this far back rather than attempting "all of
# history".
DEFAULT_LOOKBACK_HOURS = 24

# Upper bound on how much wall-clock time a single cycle's window can span
# -- fixes a bug where a stalled "partial" cycle's window grew wider every
# retry instead of staying bounded (window_stop_dt was always "now"). Also
# protects the manual trigger route, which has no cadence of its own. MUST
# stay strictly larger than the LSST job's interval (see scheduler.py's
# assertion) or normal jitter would trip this on every healthy cycle.
# Provisional value tied to the still-open interval decision. Full
# investigation and real burst numbers: docs/lsst-ingestion-recovery.md.
MAX_WINDOW_SPAN = timedelta(minutes=30)

# How far in the past every window ends, to give alerts time to reach Fink. The
# window filters on observation time, so anything that arrives after its window
# has been read is missed for good.
#
# 45 minutes is a cautious choice, NOT a measured maximum. In a sample of 2,824
# alerts from one night, 4 to 6% were still missing 11 to 14 minutes after they
# were observed; nothing older was sampled, so the longest delay is unknown.
# Raising this only makes alerts appear later. Lowering it risks losing them.
# Evidence: docs/lsst-ingestion-recovery.md.
SETTLE_DELAY = timedelta(minutes=45)

# Larger fetch size used ONLY by _fetch_cluster's targeted same-timestamp
# recovery, never for normal paging (see PAGE_SIZE). Confirmed live: the
# largest same-timestamp cluster found so far is 2,288 alerts, giving
# ~2.2x headroom. Details: docs/lsst-ingestion-recovery.md.
CLUSTER_FETCH_SIZE = 5000

# Per-attempt HTTP timeout for one page, down from a single 90s attempt.
#
# Same reasoning as fink_service's FETCH_TIMEOUT_SECONDS, but NOT the same
# number: Fink/ZTF pulls 100 records per request and answers in ~1s, while a
# page here is up to PAGE_SIZE=500 (CLUSTER_FETCH_SIZE=5000 on a recovery
# fetch), so it needs real headroom for when Rubin is observing again.
#
# 30s x 3 attempts plus ~3s of backoff is ~93s of worst case per request,
# against the 90s a single attempt could already burn. So retries are
# essentially free in worst-case terms while turning a transient 504 from a
# lost cycle into a recovered one.
FETCH_TIMEOUT_SECONDS = 30.0

# Attempts per page, matching fink_service and app/api/images.py.
FETCH_MAX_ATTEMPTS = 3

# Gateway statuses worth re-asking. THIS IS THE DIVERGENCE FROM FINK: the
# 504s that cost whole LSST cycles on 2026-09-13/14 arrive as an HTTP
# *status*, not as an exception, so fink_service's TransportError-only
# predicate would not have retried a single one of them. A 4xx still is not
# retried -- that is an answer, not a hiccup.
_RETRYABLE_STATUSES = frozenset({502, 503, 504})


def _is_retryable_fetch_error(exc: BaseException) -> bool:
    """Transport failures, plus the gateway statuses that mean 'try again'."""
    if isinstance(exc, httpx.TransportError):
        return True
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in _RETRYABLE_STATUSES
    )


def _is_transient_failure(exc: BaseException) -> bool:
    """Whether a fetch that failed for good is Fink being briefly unavailable
    (a gateway status or a timeout), which is logged as WARNING, not ERROR."""
    if isinstance(exc, httpx.TimeoutException):
        return True
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in _RETRYABLE_STATUSES
    )


# How many consecutive "partial" IngestionLog cycles with an IDENTICAL
# window_start must be observed before check_stall() reports a stall. Only
# meaningful now that MAX_WINDOW_SPAN keeps that window genuinely stable
# across repeated failures -- see docs/lsst-ingestion-recovery.md.
STALL_THRESHOLD_CYCLES = 3

# IngestionLog status of a run that did nothing because the database had reached
# settings.lsst_storage_limit_mb. Not a check of Fink, a failure or a stall. The
# cursor stays where it was, so the first run with room again resumes from there.
STATUS_PAUSED = "paused"

# IngestionLog status of a run that did nothing because no time past the cursor
# is SETTLE_DELAY old yet. Expected on the first runs after SETTLE_DELAY is
# introduced or raised, because the saved cursor is then too recent.
STATUS_WAITING = "waiting"

# Runs that never asked Fink for anything. They say nothing about whether
# ingestion is stuck, so check_stall() leaves them out.
_NOT_ATTEMPTED = (STATUS_PAUSED, STATUS_WAITING)

_DATABASE_SIZE_SQL = "SELECT pg_database_size(current_database())"

# Stable machine key that identifies this source in alert_sources — distinct
# from "fink_ztf" so ZTF and LSST alerts remain distinguishable in
# alerts_live via source_id, the same mechanism that already keeps CHIME/FRB
# rows distinguishable from everything else.
LSST_SOURCE_NAME = "fink_lsst"


# --------------------------------------------------------------------------- #
# Pure helpers — no I/O, easy to unit-test                                    #
# --------------------------------------------------------------------------- #

def _is_valid_lsst_alert(alert: dict) -> bool:
    """Return True only if the mandatory identifying fields are present.

    Alerts missing sky position or identifiers cannot be stored meaningfully.
    """
    return (
        alert.get("r:diaObjectId") is not None
        and alert.get("r:diaSourceId") is not None
        and alert.get("r:ra") is not None
        and alert.get("r:dec") is not None
    )


def _mjd_to_datetime(mjd: float) -> datetime:
    return Time(mjd, format="mjd").to_datetime(timezone=timezone.utc)


def _mjd_to_jd(mjd: float) -> float:
    """Exact MJD -> JD conversion (JD = MJD + 2400000.5). LSST alerts carry
    no direct JD field, only midpointMjdTai; this is precise arithmetic, not
    an approximation."""
    return mjd + 2400000.5


def _extract_cats_score(alert: dict) -> Optional[float]:
    """Best available single confidence score on the LSST side: the CATS
    classifier's class-confidence (f:clf_cats_score). This is NOT the same
    metric or model as any of ZTF's SuperNNova-family scores — see module
    docstring — it is simply the closest analogue Fink's LSST schema offers.
    """
    val = alert.get("f:clf_cats_score")
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Service                                                                      #
# --------------------------------------------------------------------------- #

class LsstFinkIngestionService:
    """Ingests live Rubin/LSST alerts from Fink's LSST-specific REST API."""

    def __init__(self, api_url: str = LSST_API_URL) -> None:
        self._api_url = api_url
        # For log levels and the per-cycle summary only; no control flow
        # that affects retries or the cursor reads these.
        self._failed_tags: set[str] = set()
        self._last_failure_transient = False

    # ----------------------------------------------------------------------- #
    # Public entry point                                                        #
    # ----------------------------------------------------------------------- #

    async def ingest(self, session: AsyncSession) -> int:
        """Run one ingestion cycle across all LSST_TAGS.

        The date window is [last successful run's stop, min(now -
        SETTLE_DELAY, last successful run's stop + MAX_WINDOW_SPAN)) —
        advancing a real cursor, not a fixed-count fetch (see module
        docstring), with a hard cap on how much time a single cycle's window
        can cover. If that window is empty, because the cursor is newer than
        now - SETTLE_DELAY, Fink is not called, the cursor stays where it is
        and the run is logged as "waiting".

        All-or-nothing per cycle: if EVERY tag fully drains its window, the
        cursor advances to window_stop_dt and this run is marked
        "completed". If ANY tag does not (safety cap hit, an HTTP error, or
        an unrecovered same-timestamp cluster — see _fetch_tag_window), the
        run is marked "partial", and the NEXT cycle retries a genuinely
        identical window (MAX_WINDOW_SPAN caps window_stop_dt as well as
        window_start_dt — see its docstring). Re-covering already-ingested
        alerts this way is harmless (ON CONFLICT DO NOTHING); silently
        advancing past unconfirmed data would not be. Rows are never
        deleted, matching the retention philosophy already established for
        ZTF alerts.

        Nothing is fetched or stored while the database is at or above
        settings.lsst_storage_limit_mb; the run is logged as "paused".

        Returns:
            Number of rows **actually inserted** (duplicate skips excluded).
        """
        size_mb = await self._database_size_mb(session)
        if size_mb is not None and size_mb >= settings.lsst_storage_limit_mb:
            await self._log_paused(session, size_mb)
            return 0

        window_start_dt = await self._get_window_start(session)
        # Capped at MAX_WINDOW_SPAN so a stalled/catching-up window can
        # never grow unboundedly -- see MAX_WINDOW_SPAN's docstring. When
        # caught up, min() resolves to now - SETTLE_DELAY.
        window_stop_dt = min(
            datetime.now(timezone.utc) - SETTLE_DELAY,
            window_start_dt + MAX_WINDOW_SPAN,
        )
        if window_stop_dt <= window_start_dt:
            await self._log_waiting(session, window_start_dt)
            return 0

        log = IngestionLog(
            source=LSST_SOURCE_NAME,
            query_params={
                "tags": LSST_TAGS,
                "window_start": window_start_dt.isoformat(),
                "window_stop": window_stop_dt.isoformat(),
            },
            status="running",
        )
        session.add(log)
        await session.flush()

        inserted = 0
        had_http_error = False
        all_exhausted = True
        self._failed_tags = set()

        try:
            source_id = await self._ensure_source(session)

            for tag in LSST_TAGS:
                alerts, exhausted, _reached = await self._fetch_tag_window(
                    tag, window_start_dt, window_stop_dt
                )
                if alerts is None:
                    had_http_error = True
                    all_exhausted = False
                    self._failed_tags.add(tag)
                    continue

                if not exhausted:
                    all_exhausted = False

                for alert in alerts:
                    if not _is_valid_lsst_alert(alert):
                        logger.warning(
                            "Skipping invalid LSST alert (missing diaObjectId/"
                            "diaSourceId/ra/dec)"
                        )
                        continue
                    try:
                        inserted += await self._insert_alert(session, alert, tag, source_id)
                    except Exception as exc:
                        logger.warning(
                            "Skipping LSST alert %r (tag=%s): %s",
                            alert.get("r:diaSourceId"), tag, exc,
                        )

            if all_exhausted:
                # The window was fully drained, so the next run resumes from
                # its stop time. That resume point goes in cursor_position;
                # completed_at means what it means for every other source --
                # when this run finished. Conflating the two is what made 577
                # historical rows report a negative duration.
                log.cursor_position = window_stop_dt
                log.completed_at = datetime.now(timezone.utc)
                log.status = "failed" if (had_http_error and inserted == 0) else "completed"
            else:
                # Do NOT advance the cursor -- the next cycle retries this
                # exact window from scratch rather than risk skipping
                # whatever wasn't confirmed fully drained this time. Leaving
                # cursor_position NULL is what encodes that: _get_window_start
                # only ever resumes from a row that has one.
                log.completed_at = datetime.now(timezone.utc)
                log.status = "partial"
                if self._failed_tags:
                    logger.warning(
                        "%d of %d tags failed, window kept for retry [%s, %s]",
                        len(self._failed_tags), len(LSST_TAGS),
                        window_start_dt, window_stop_dt,
                    )
                else:
                    logger.warning(
                        "LSST ingestion did not fully drain its window for at "
                        "least one tag; the next cycle will retry the identical "
                        "window [%s, %s] rather than advance past it.",
                        window_start_dt, window_stop_dt,
                    )

            log.objects_ingested = inserted
            await session.commit()

        except Exception as exc:
            logger.error("LSST ingestion run aborted: %s", exc, exc_info=True)
            try:
                log.status = "failed"
                log.error_message = str(exc)[:2000]
                log.completed_at = datetime.now(timezone.utc)
                await session.commit()
            except Exception as commit_exc:
                logger.error(
                    "Failed to persist IngestionLog failure record: %s", commit_exc
                )
            return 0

        logger.info(
            "LSST/Rubin ingestion complete: %d inserted across %d tags",
            inserted, len(LSST_TAGS),
        )
        return inserted

    async def check_stall(self, session: AsyncSession) -> dict:
        """Report whether LSST ingestion looks genuinely stuck, for
        surfacing through GET /api/ingest/lsst/status -- deliberately not
        GET /api/health/ping, which stays pure process liveness (see that
        endpoint's docstring for why the two are kept separate).

        If the latest run was paused for lack of storage, that is reported as
        ``paused`` with its reason, never as a stall. Paused and waiting runs are
        also left out of the streak below, so they neither look like a stall nor
        hide one.

        Stalled means: the last STALL_THRESHOLD_CYCLES IngestionLog rows
        for this source are all status == "partial" AND share an identical
        window_start (see MAX_WINDOW_SPAN's docstring for why this is only
        a meaningful signal now). Intended for each status-check poll, not
        the ingestion hot path -- ingestion_log is a small table, so this
        is a cheap read.
        """
        runs = (
            select(IngestionLog.status, IngestionLog.query_params, IngestionLog.error_message)
            .where(IngestionLog.source == LSST_SOURCE_NAME)
            .order_by(IngestionLog.id.desc())
        )
        latest = (await session.execute(runs.limit(1))).all()
        if latest and latest[0].status == STATUS_PAUSED:
            return {
                "stalled": False,
                "consecutive_partial_cycles": 0,
                "paused": True,
                "pause_reason": latest[0].error_message,
            }

        result = await session.execute(
            runs.where(IngestionLog.status.not_in(_NOT_ATTEMPTED)).limit(STALL_THRESHOLD_CYCLES)
        )
        rows = result.all()

        if len(rows) < STALL_THRESHOLD_CYCLES:
            return {
                "stalled": False, "consecutive_partial_cycles": len(rows), "paused": False,
            }

        if not all(r.status == "partial" for r in rows):
            return {"stalled": False, "consecutive_partial_cycles": 0, "paused": False}

        window_starts = {
            (r.query_params or {}).get("window_start") for r in rows
        }
        if len(window_starts) == 1:
            return {
                "stalled": True,
                "consecutive_partial_cycles": len(rows),
                "stuck_window_start": window_starts.pop(),
                "paused": False,
            }

        return {"stalled": False, "consecutive_partial_cycles": 0, "paused": False}

    # ----------------------------------------------------------------------- #
    # Internal helpers                                                          #
    # ----------------------------------------------------------------------- #

    async def _database_size_mb(self, session: AsyncSession) -> Optional[float]:
        """Size of this database in MiB, or None if it could not be read.

        None lets the run go ahead: a broken check must not stop ingestion.
        """
        try:
            size = (await session.execute(text(_DATABASE_SIZE_SQL))).scalar_one()
            return size / (1024 * 1024)
        except Exception as exc:
            logger.warning(
                "Could not read the database size (%s: %s); running LSST ingestion "
                "without the storage check", type(exc).__name__, exc,
            )
            # The failed statement aborted the transaction; nothing is pending.
            await session.rollback()
            return None

    async def _log_paused(self, session: AsyncSession, size_mb: float) -> None:
        """Record a run that was skipped because the database is too full."""
        reason = (
            f"Paused: the database is {size_mb:.1f} MB, at or above the "
            f"{settings.lsst_storage_limit_mb} MB limit (LSST_STORAGE_LIMIT_MB). "
            "Nothing was fetched and the cursor did not move."
        )
        logger.warning("LSST ingestion %s", reason[0].lower() + reason[1:])
        now = datetime.now(timezone.utc)
        session.add(
            IngestionLog(
                source=LSST_SOURCE_NAME,
                query_params={
                    "database_size_mb": round(size_mb, 1),
                    "storage_limit_mb": settings.lsst_storage_limit_mb,
                },
                status=STATUS_PAUSED,
                error_message=reason,
                objects_ingested=0,
                started_at=now,
                completed_at=now,
            )
        )
        await session.commit()

    async def _log_waiting(self, session: AsyncSession, cursor: datetime) -> None:
        """Record a run that had no settled time to ask about yet."""
        reason = (
            f"Waiting: alerts are requested {SETTLE_DELAY.total_seconds() / 60:.0f} "
            f"minutes after observation, and everything up to {cursor.isoformat()} has "
            "already been requested. Nothing was fetched and the cursor did not move."
        )
        logger.info("LSST ingestion %s", reason[0].lower() + reason[1:])
        now = datetime.now(timezone.utc)
        session.add(
            IngestionLog(
                source=LSST_SOURCE_NAME,
                query_params={"window_start": cursor.isoformat()},
                status=STATUS_WAITING,
                error_message=reason,
                objects_ingested=0,
                started_at=now,
                completed_at=now,
            )
        )
        await session.commit()

    async def _get_window_start(self, session: AsyncSession) -> datetime:
        """Resume from the furthest cursor a completed run has reached.

        Reads `cursor_position`, NOT `completed_at`: the latter is wall-clock
        completion time for every source and says nothing about how far this
        one got. Ordering by the cursor rather than by recency also means a
        late-finishing run that covered an earlier window cannot drag the
        resume point backwards.

        Only "completed" runs carry a cursor -- partial and failed runs leave
        it NULL so their window is retried rather than skipped. Falls back to
        DEFAULT_LOOKBACK_HOURS when no completed run exists yet.
        """
        result = await session.execute(
            select(IngestionLog.cursor_position)
            .where(
                IngestionLog.source == LSST_SOURCE_NAME,
                IngestionLog.status == "completed",
                IngestionLog.cursor_position.isnot(None),
            )
            .order_by(IngestionLog.cursor_position.desc())
            .limit(1)
        )
        last = result.scalar_one_or_none()
        if last is not None:
            return last
        return datetime.now(timezone.utc) - timedelta(hours=DEFAULT_LOOKBACK_HOURS)

    async def _ensure_source(self, session: AsyncSession) -> int:
        """Return ``alert_sources.id`` for ``fink_lsst``, seeding if absent."""
        result = await session.execute(
            select(AlertSource).where(AlertSource.name == LSST_SOURCE_NAME)
        )
        source = result.scalar_one_or_none()

        if source is None:
            source = AlertSource(
                name=LSST_SOURCE_NAME,
                display_name="Fink (LSST/Rubin)",
                source_type="broker",
                base_url="https://api.lsst.fink-portal.org/api/v1/",
                is_active=True,
            )
            session.add(source)
            await session.flush()
            logger.info("Seeded alert_sources row: %s", LSST_SOURCE_NAME)

        return source.id

    async def _fetch_tag_window(
        self, tag: str, start_dt: datetime, stop_dt: datetime
    ) -> tuple[Optional[list[dict]], bool, float]:
        """Fetch every alert for `tag` within [start_dt, stop_dt), paging
        BACKWARD from stop_dt toward start_dt.

        Confirmed live (2026-07-31; see module docstring's "Pagination
        ordering" section): the API returns alerts in DESCENDING order by
        r:midpointMjdTai (newest first), not ascending. `start_dt` therefore
        stays FIXED as the true window floor, and the query's `stopdate`
        shrinks to PAGE_OVERLAP after the oldest timestamp seen in the page
        just fetched. Each page therefore returns again the exposure the
        previous page ended in, because that page may have held only part of
        it. Alerts returned twice are dropped here by r:diaSourceId, so each
        alert appears once in the result. The same alert found under another
        tag is not affected.

        Returns (alerts, exhausted, reached_mjd):
          alerts     — collected alert dicts, or None if the very first page
                       failed outright (HTTP/parse error).
          exhausted  — True if the window was fully drained (a short page,
                       a naturally empty result, or a cursor that reached
                       start_dt) before MAX_PAGES_PER_TAG was reached.
                       False if the safety cap was hit, an HTTP error
                       interrupted paging partway through, the cursor
                       could not move further back (missing timestamp, or
                       exposures closer together than PAGE_OVERLAP that
                       fill a page), or a full-page same-timestamp cluster
                       could not be confirmed drained even after a targeted
                       recovery attempt (see below).
          reached_mjd — start_dt's MJD if the window was fully drained;
                       otherwise the stopdate paging had got to, or the
                       timestamp of a cluster that could not be recovered.

        A single visit can produce many alerts sharing one identical
        midpointMjdTai, with no finer secondary sort key to resume partway
        through them. The overlap handles an exposure that is split by a page
        but smaller than one. If an ENTIRE full page shares one timestamp,
        overlapping would only return that page again, so this triggers a
        targeted recovery fetch (_fetch_cluster) rather than guessing; only if
        that's also capped
        is the tag marked NOT exhausted with a loud ERROR log. Real
        cluster sizes and the investigation behind this design:
        docs/lsst-ingestion-recovery.md.
        """
        collected: list[dict] = []
        seen_ids: set = set()

        def collect(alerts: list[dict]) -> None:
            """Add the alerts not seen yet. One without a diaSourceId cannot be
            compared, so it is kept; ingest() skips it as invalid."""
            for alert in alerts:
                source_id = alert.get("r:diaSourceId")
                if source_id is not None:
                    if source_id in seen_ids:
                        continue
                    seen_ids.add(source_id)
                collected.append(alert)

        # `cursor_dt` is the shrinking stop-side boundary (walking
        # backward); start_dt itself never moves.
        cursor_dt = stop_dt
        start_mjd = Time(start_dt).mjd
        # Ask from just before start_dt, for two reasons. It is also the previous
        # window's stop, and Fink can leave an exposure at that very moment out of
        # both. And a startdate on a round time loses far more: at exactly 06:00
        # (MJD x.25) Fink leaves out every alert whose MJD begins with x.25, which
        # is the next 14 minutes.
        start_str = (start_dt - FINK_DATE_MARGIN).strftime("%Y-%m-%d %H:%M:%S.%f")

        for _ in range(MAX_PAGES_PER_TAG):
            cursor_str = cursor_dt.strftime("%Y-%m-%d %H:%M:%S.%f")
            cursor_mjd = Time(cursor_dt).mjd
            batch = await self._fetch_page(tag, start_str, cursor_str)

            if batch is None:
                return (collected if collected else None), False, cursor_mjd

            if not batch:
                return collected, True, start_mjd

            first_mjd = batch[0].get("r:midpointMjdTai")
            last_mjd = batch[-1].get("r:midpointMjdTai")
            full_page = len(batch) == PAGE_SIZE

            if full_page and first_mjd is not None and first_mjd == last_mjd:
                cluster_mjd = last_mjd
                recovered = await self._fetch_cluster(tag, cluster_mjd)

                if recovered is None:
                    if self._last_failure_transient:
                        logger.warning(
                            "LSST tag %r: the follow-up fetch for a same-timestamp "
                            "cluster at r:midpointMjdTai=%s hit a gateway error or "
                            "timeout; window kept for retry.",
                            tag, cluster_mjd,
                        )
                    else:
                        logger.error(
                            "LSST tag %r: a full page of %d alerts all share "
                            "r:midpointMjdTai=%s, and a targeted follow-up fetch "
                            "capped at CLUSTER_FETCH_SIZE=%d alerts could not "
                            "confirm the cluster's true size -- this exceeds "
                            "automatic recovery. Marking this tag's window as NOT "
                            "exhausted; the next cycle retries the identical window "
                            "rather than advancing past unconfirmed data.",
                            tag, PAGE_SIZE, cluster_mjd, CLUSTER_FETCH_SIZE,
                        )
                    collect(batch)
                    return collected, False, cluster_mjd

                # Confirmed the full cluster (not just this one capped page of
                # it) -- safe to treat as drained and keep paging past it,
                # rather than giving up on the tag.
                collect(recovered)
                logger.warning(
                    "LSST tag %r: recovered a %d-alert same-timestamp "
                    "cluster at r:midpointMjdTai=%s via a targeted "
                    "follow-up fetch (a normal PAGE_SIZE=%d page alone "
                    "could not confirm it was fully drained).",
                    tag, len(recovered), cluster_mjd, PAGE_SIZE,
                )
                # Step past the cluster, with no overlap: all of it is captured,
                # and returning it again would stop the paging below.
                next_cursor_dt = _mjd_to_datetime(cluster_mjd) - FINK_DATE_MARGIN
            else:
                collect(batch)
                if not full_page:
                    return collected, True, start_mjd
                if last_mjd is None:
                    return collected, False, cursor_mjd
                next_cursor_dt = _mjd_to_datetime(last_mjd) + PAGE_OVERLAP

            if next_cursor_dt <= start_dt:
                # Nothing is left between the window start and the cursor. This
                # compares the cursor, not last_mjd: a page ending exactly at the
                # start may still have split the exposure there, so that exposure
                # is asked for again first.
                return collected, True, start_mjd

            if next_cursor_dt >= cursor_dt:
                # The next request would return this same page, or a newer one.
                # Happens when exposures less than PAGE_OVERLAP apart hold more
                # alerts than a page, or if Fink ignores the stopdate. What lies
                # beyond is unknown, so stop and report NOT exhausted.
                logger.warning(
                    "LSST tag %r: paging cannot move past r:midpointMjdTai=%s; "
                    "window kept for retry.",
                    tag, last_mjd,
                )
                return collected, False, cursor_mjd

            cursor_dt = next_cursor_dt

        logger.warning(
            "Hit MAX_PAGES_PER_TAG=%d for tag %r; more alerts may remain in "
            "this window. The next cycle retries the identical window.",
            MAX_PAGES_PER_TAG, tag,
        )
        return collected, False, Time(cursor_dt).mjd

    async def _fetch_page(
        self, tag: str, start: str, stop: str, n: int = PAGE_SIZE
    ) -> Optional[list[dict]]:
        """GET one page from LSST Fink's /api/v1/tags for one tag.

        `start`/`stop` are ISO datetime strings ("%Y-%m-%d %H:%M:%S.%f") --
        confirmed live against the real API to parse correctly, unlike a raw
        MJD numeric string, which the API documents as accepted but which
        actually returns a 500 (verified 2026-07). `n` defaults to PAGE_SIZE
        for normal paging; _fetch_cluster passes CLUSTER_FETCH_SIZE instead
        for its one-off targeted recovery fetch.

        Returns a list of alert dicts on success, or None on any HTTP/parse
        error (caller treats that as a failure and does not advance the
        ingestion cursor past this point).
        """
        params = {
            "tag": tag,
            "n": n,
            "startdate": start,
            "stopdate": stop,
            "output-format": "json",
        }
        self._last_failure_transient = False
        attempts_made = 0
        try:
            async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_SECONDS) as client:
                async for attempt in AsyncRetrying(
                    stop=stop_after_attempt(FETCH_MAX_ATTEMPTS),
                    wait=wait_exponential(multiplier=1, min=1, max=10),
                    retry=retry_if_exception(_is_retryable_fetch_error),
                    before_sleep=lambda rs: logger.warning(
                        "LSST fetch for tag %r failed with %s, retrying "
                        "(attempt %d/%d)",
                        tag,
                        type(rs.outcome.exception()).__name__,
                        rs.attempt_number,
                        FETCH_MAX_ATTEMPTS,
                    ),
                    reraise=True,
                ):
                    attempts_made = attempt.retry_state.attempt_number
                    with attempt:
                        resp = await client.get(self._api_url, params=params)
                        # Turn a retryable gateway status into an exception so
                        # tenacity can see it. Every other status falls through
                        # to the non-200 branch below and is NOT retried.
                        if resp.status_code in _RETRYABLE_STATUSES:
                            resp.raise_for_status()
        except httpx.HTTPError as exc:
            # Distinct from the per-attempt warning above: this means we gave
            # up. Logs the exception TYPE because httpx timeouts and connection
            # errors all stringify to the empty string.
            self._last_failure_transient = _is_transient_failure(exc)
            self._failed_tags.add(tag)
            log_give_up = logger.warning if self._last_failure_transient else logger.error
            log_give_up(
                "Giving up on LSST tag %r after %d attempt(s): %s: %s",
                tag, attempts_made, type(exc).__name__,
                str(exc) or "(no message)",
            )
            return None

        if resp.status_code != 200:
            self._failed_tags.add(tag)
            logger.error(
                "LSST Fink returned HTTP %d for tag %r: %.200s",
                resp.status_code, tag, resp.text,
            )
            return None

        try:
            data = resp.json()
        except Exception as exc:
            self._failed_tags.add(tag)
            logger.error("Failed to parse LSST Fink JSON for tag %r: %s", tag, exc)
            return None

        if not isinstance(data, list):
            self._failed_tags.add(tag)
            logger.warning(
                "Unexpected LSST Fink response shape for %r: %s",
                tag, type(data).__name__,
            )
            return None

        return data

    async def _fetch_cluster(
        self, tag: str, cluster_mjd: float
    ) -> Optional[list[dict]]:
        """Targeted recovery fetch for a same-timestamp cluster that a
        normal PAGE_SIZE page could not confirm was fully drained (see the
        cluster-detection branch in _fetch_tag_window).

        Queries a narrow +/-2s bracket around cluster_mjd with
        CLUSTER_FETCH_SIZE (much larger than PAGE_SIZE), then filters the
        result down to exactly cluster_mjd -- this exact-match filter is
        what makes the bracket width safe, not the width itself. The +/-2s
        width was verified against real visit-timestamp gap data, not
        assumed: docs/lsst-ingestion-recovery.md.

        Returns the exact-timestamp alert list if CLUSTER_FETCH_SIZE was
        enough to capture it uncapped, or None if even this generous fetch
        was itself capped or failed -- the caller falls back to the
        existing defensive not-exhausted behavior.
        """
        center_dt = _mjd_to_datetime(cluster_mjd)
        start_str = (center_dt - timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S.%f")
        stop_str = (center_dt + timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S.%f")

        batch = await self._fetch_page(tag, start_str, stop_str, n=CLUSTER_FETCH_SIZE)
        if batch is None or len(batch) >= CLUSTER_FETCH_SIZE:
            return None

        return [r for r in batch if r.get("r:midpointMjdTai") == cluster_mjd]

    async def _insert_alert(
        self,
        session: AsyncSession,
        alert: dict,
        tag: str,
        source_id: int,
    ) -> int:
        """Insert one alert into ``alerts_live`` using ON CONFLICT DO NOTHING.

        Same idempotent-rerun conflict target as the ZTF path
        (uq_alerts_live_source_external on (source_id, external_id)) —
        source_id differs (fink_lsst vs fink_ztf), so this can never collide
        with a ZTF row even if diaSourceId and candid happened to coincide.

        Returns:
            ``1`` if the row was inserted, ``0`` if it was a duplicate.
        """
        mjd = alert.get("r:midpointMjdTai")

        stmt = (
            pg_insert(AlertLive)
            .values(
                source_id=source_id,
                # diaSourceId is the per-detection identifier -- the LSST
                # analogue of ZTF's candid, and the natural external_id.
                external_id=str(alert["r:diaSourceId"]),
                ra=alert.get("r:ra"),
                dec=alert.get("r:dec"),
                alert_type="lsst_fink",
                # No single-label classification field exists on LSST's
                # schema (see module docstring) -- the matched tag is the
                # most honest classification label available.
                classification=tag,
                classification_score=_extract_cats_score(alert),
                jd=_mjd_to_jd(mjd) if mjd is not None else None,
                detected_at=_mjd_to_datetime(mjd) if mjd is not None else None,
                raw_payload=trim_payload(alert, LSST_KEPT_KEYS),
            )
            .on_conflict_do_nothing(constraint="uq_alerts_live_source_external")
        )
        result = await session.execute(stmt)
        return result.rowcount
