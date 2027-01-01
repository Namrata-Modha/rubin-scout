"""
Ingestion Scheduler.

Runs periodic pulls from TNS (primary) and ALeRCE (enrichment) to keep
the local database up to date. Runs as a background task within the FastAPI app.

TNS: Primary discovery feed (new transients)
ALeRCE: Enrichment layer (light curves, ML classifications)
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, select, update

from app.config import get_settings
from app.database import async_session
from app.enrichment.crossmatch import EnrichmentService
from app.enrichment.gw_crossmatch import (
    GWOSC_API_URL,
    GWCrossMatchService,
    _fetch_gwosc_payload,
    fetch_gwosc_catalog_index,
)
from app.ingestion.alerce_service import AlerceIngestionService
from app.ingestion.chime_service import ChimeFRBIngestionService
from app.ingestion.fink_service import TRIGGER_SCHEDULER, FinkIngestionService
from app.ingestion.lsst_service import MAX_WINDOW_SPAN, LsstFinkIngestionService
from app.ingestion.tns_service import TNSIngestionService
from app.models.models import IngestionLog, Object

settings = get_settings()
logger = logging.getLogger(__name__)

tns_service = TNSIngestionService()
alerce_service = AlerceIngestionService()
chime_service = ChimeFRBIngestionService()
fink_service = FinkIngestionService()
lsst_service = LsstFinkIngestionService()
enrichment_service = EnrichmentService()
gw_service = GWCrossMatchService()

# IngestionLog.source for the weekly GWOSC refresh. Named for the data source
# rather than the job, matching every other value in that column --
# alerce_api, chimefrb_catalog, fink_ztf, fink_lsst, tns_csv. "gw_refresh"
# would have been the odd one out, describing the schedule instead of where
# the rows come from.
GW_SOURCE_NAME = "gwosc_catalog"

# The weekly refresh fires Fridays 23:20 UTC. A restart used to reset an
# interval trigger, so frequent deploys meant it might never run; a cron slot
# does not move. On startup the refresh only runs if the last completed one is
# older than this (a week plus a day of slack), as a catch-up after downtime.
GW_REFRESH_STALE_AFTER = timedelta(days=8)
# A missed Friday slot (process down at 23:20) still runs if the process is
# back within this window; coalesce folds any backlog into a single run.
GW_REFRESH_MISFIRE_GRACE_SECONDS = 24 * 3600
# The startup catch-up is due "now", but the scheduler's first wake-up comes
# ~17-20 s after jobs are added -- far past APScheduler's 1 s default grace --
# so without an explicit grace it was skipped as "missed" on every restart.
GW_REFRESH_STARTUP_MISFIRE_GRACE_SECONDS = 3600

# Same reasoning for the other jobs that were left on the 1 s default: a
# daily/monthly cron slot, or a due-at-startup run, is skipped as missed if the
# event loop is busy (or the scheduler wakes late) when it fires.
FINK_INGESTION_MISFIRE_GRACE_SECONDS = 3600
CHIME_INGESTION_MISFIRE_GRACE_SECONDS = 24 * 3600

# 15 minutes -- confirmed against real Fink LSST data (see
# docs/lsst-ingestion-recovery.md): the worst known 15-minute window needs 17 of
# the 60 pages that MAX_PAGES_PER_TAG allows, so this interval keeps
# steady-state cycles comfortably clear of it. That burst is from the night of
# 2026-07-14; Rubin has been delivering alerts again since 2026-10-30. MUST stay
# strictly less than MAX_WINDOW_SPAN below.
#
# lsst_service.SETTLE_DELAY moves each window into the past but does not change
# its width, which in steady state is still one interval. So the assertion needs
# no term for it, and catching up still gains MAX_WINDOW_SPAN minus one interval
# (15 minutes) per run.
LSST_INGESTION_INTERVAL_SECONDS = 900

assert LSST_INGESTION_INTERVAL_SECONDS < MAX_WINDOW_SPAN.total_seconds(), (
    "LSST_INGESTION_INTERVAL_SECONDS must stay strictly less than "
    "lsst_service.MAX_WINDOW_SPAN -- otherwise every steady-state cycle's "
    "natural window would routinely hit the catch-up cap, defeating its "
    "purpose. If you're intentionally changing the cadence, update "
    "MAX_WINDOW_SPAN in lsst_service.py to stay larger too."
)

# The shared TNS + ALeRCE + SIMBAD cycle must never overlap itself. If a run
# overruns its interval, APScheduler drops the triggers it missed (it would
# otherwise queue them) and fires once at the next slot: max_instances=1 stops
# a second copy starting, coalesce collapses any backlog into one run, and
# misfire_grace_time lets a run that was only briefly delayed still happen.
CYCLE_JOB_OPTIONS = {
    "max_instances": 1,
    "coalesce": True,
    "misfire_grace_time": 300,
}

# Global scheduler instance
_scheduler = None


async def run_ingestion_cycle():
    """Execute one full ingestion + enrichment cycle."""
    logger.info("=" * 60)
    logger.info("Starting ingestion cycle")
    start = datetime.now(timezone.utc)

    async with async_session() as session:
        try:
            # PRIMARY SOURCE: Pull new discoveries from TNS. Most cycles download
            # nothing: yesterday's file is fetched once, and at most one missing
            # older file is asked for per cycle.
            logger.info("Fetching new objects from TNS...")
            tns_count = await tns_service.ingest_needed_days(session)
            logger.info(f"✓ Ingested {tns_count} objects from TNS")

            # NOTE: CHIME/FRB is deliberately NOT ingested here. Catalog 1 is a
            # static 2021 data release, so pulling it every cycle re-downloaded
            # the full VizieR VOTable ~96x/day for data that never changes. It
            # now runs on its own monthly cron job (run_chime_ingestion) plus an
            # idempotent manual trigger (POST /api/ingest/chime/trigger).

            # ENRICHMENT: Pull light curves and classifications from ALeRCE
            logger.info("Enriching with ALeRCE data...")
            alerce_count = await alerce_service.ingest_recent(
                session,
                lookback_days=settings.ingestion_lookback_days,
            )
            logger.info(f"✓ Enriched {alerce_count} objects with ALeRCE data")

            # ENRICHMENT: Cross-match with SIMBAD for catalog associations.
            # FRBs are excluded: CHIME/FRB positions are ~arcminute-scale, so a
            # 5-arcsec SIMBAD cone search (~180x tighter than the uncertainty)
            # would only ever surface chance coincidences dressed up as
            # associations. See EnrichmentService.enrich_batch for the matching
            # defensive guard.
            if enrichment_service.simbad_paused():
                logger.debug("SIMBAD step is paused; skipping")
            else:
                logger.info("Cross-matching with SIMBAD...")
                query = (
                    select(Object)
                    .where(Object.cross_match_catalog.is_(None))
                    .where(Object.classification.is_distinct_from("FRB"))
                )
                # Excluded in the query, ahead of the LIMIT: filtering the 50
                # rows afterwards would leave the queue stuck behind them.
                recently_failed = enrichment_service.recently_failed_oids()
                recent_no_match = enrichment_service.recent_no_match_oids()
                recently_unreadable = enrichment_service.recently_unreadable_oids()
                skipped = recently_failed | recent_no_match | recently_unreadable
                if skipped:
                    query = query.where(Object.oid.not_in(skipped))
                result = await session.execute(
                    query.order_by(Object.created_at.desc()).limit(50)
                )
                unenriched = result.scalars().all()

                if unenriched:
                    enriched = await enrichment_service.enrich_batch(session, unenriched)
                    logger.info(f"✓ Enriched {enriched} objects with SIMBAD data")
                elif skipped:
                    logger.info(
                        f"✓ No unenriched objects to try "
                        f"({len(recently_failed)} skipped as recently failed, "
                        f"{len(recent_no_match)} skipped as recent no match, "
                        f"{len(recently_unreadable)} skipped as unreadable)"
                    )
                else:
                    logger.info("✓ No unenriched objects found")

        except Exception as e:
            logger.error(f"✗ Ingestion cycle failed: {e}", exc_info=True)

    elapsed = (datetime.now(timezone.utc) - start).total_seconds()
    logger.info(f"Ingestion cycle completed in {elapsed:.1f}s")
    logger.info("=" * 60)


async def keepalive_ping():
    """Run a minimal SELECT 1 to keep the SQLAlchemy connection pool warm."""
    from sqlalchemy import text as sa_text
    async with async_session() as session:
        try:
            await session.execute(sa_text("SELECT 1"))
        except Exception as e:
            logger.warning(f"Keep-alive ping failed: {e}")


async def _record_reconciliation(session, log, summary: dict) -> None:
    """Attach the reconciliation outcome to the refresh's IngestionLog row.

    Best-effort and never raises: the seed it belongs to is already committed,
    so failing to annotate it must not turn a successful refresh into an
    error. Writes into query_params rather than status for the same reason.
    """
    try:
        await session.rollback()
        merged = dict(log.query_params or {})
        merged["reconciliation"] = {
            "retired": len(summary.get("retired", [])),
            "retired_unresolved": len(summary.get("retired_unresolved", [])),
            "unretired": len(summary.get("unretired", [])),
            "skipped_reason": summary.get("skipped_reason"),
            "error": summary.get("error"),
        }
        # No session.add: `log` is already persistent by this point, so
        # mutating it is enough for the flush to emit an UPDATE.
        log.query_params = merged
        await session.commit()
    except Exception as exc:
        logger.warning("Could not record reconciliation summary: %s", exc)


async def refresh_gw_events():
    """Re-seed GW events from GWOSC, then reconcile retired superevent IDs.

    Two halves of one weekly pass, sharing a single fetch of the GWOSC feed:

      1. ``seed_gw_events`` upserts everything GWOSC still publishes, so new
         GWTC catalog releases land.
      2. ``reconcile_retired_events`` handles the other direction -- an ID
         GWOSC has STOPPED publishing (renamed or withdrawn). Upsert alone
         cannot see those: it only ever touches IDs present in the feed, so a
         retired row would otherwise sit in ``gw_events`` forever alongside its
         successor.

    Reconciliation is deliberately not its own cron. It is only meaningful
    against a freshly seeded table -- a successor has to already exist locally
    before a retired row can be pointed at it.
    """
    logger.info("Refreshing GW events from GWOSC...")
    started_at = datetime.now(timezone.utc)
    query_params = {
        "url": GWOSC_API_URL,
        "trigger_source": "scheduler",
    }

    async with async_session() as session:
        # This job was the only scheduled one writing no IngestionLog row, so
        # there was no way to tell whether the weekly refresh had run at all.
        # The row is created up front, exactly as the other sources do, so a
        # run that dies mid-flight still leaves a trace.
        log = IngestionLog(
            source=GW_SOURCE_NAME,
            query_params=query_params,
            status="running",
            started_at=started_at,
        )
        session.add(log)
        await session.flush()
        # Committed now, not at the end: an uncommitted row is invisible to
        # every other connection, so a refresh that stalls mid-fetch would
        # leave no trace at all -- indistinguishable from "never ran".
        await session.commit()
        log_id = log.id

        try:
            payload = await _fetch_gwosc_payload()
            count = await gw_service.seed_gw_events(session, payload=payload)
            # seed_gw_events commits internally, which also commits the row
            # above; this second commit records the outcome on it.
            log.objects_ingested = count
            log.status = "completed"
            log.completed_at = datetime.now(timezone.utc)
            await session.commit()
            logger.info(f"✓ GW refresh complete: {count} new events seeded")
        except Exception as e:
            logger.error(f"✗ GW event refresh failed: {e}", exc_info=True)
            try:
                # Roll back first: whatever raised may have left the
                # transaction aborted, and every further statement -- the
                # commit included -- would fail with it. The "running" row was
                # committed at the start, so it survives the rollback and is
                # updated in place. An UPDATE by id, because the rollback
                # expired `log` and reading it back would need I/O.
                await session.rollback()
                await session.execute(
                    update(IngestionLog)
                    .where(IngestionLog.id == log_id)
                    .values(
                        status="failed",
                        error_message=str(e)[:2000],
                        objects_ingested=0,
                        completed_at=datetime.now(timezone.utc),
                    )
                )
                await session.commit()
            except Exception as commit_exc:
                logger.error(
                    "Failed to persist IngestionLog failure record: %s", commit_exc
                )
            return

        try:
            index = await fetch_gwosc_catalog_index(payload=payload)
            report = await gw_service.reconcile_retired_events(session, index=index)
            if report["skipped_reason"]:
                logger.warning(
                    "⚠ GW retirement reconciliation skipped: %s",
                    report["skipped_reason"],
                )
            else:
                logger.info(
                    "✓ GW reconciliation complete: %d retired with successor, "
                    "%d retired needing human review, %d un-retired",
                    len(report["retired"]),
                    len(report["retired_unresolved"]),
                    len(report["unretired"]),
                )
            # Recorded on the row, but deliberately NOT reflected in `status`.
            # Seeding is the ingestion this row reports; reconciliation is a
            # follow-on pass that already succeeded or failed independently,
            # and letting it flip the status would misreport a good seed as a
            # failed run.
            await _record_reconciliation(session, log, report)
        except Exception as e:
            # Seeding already succeeded and was committed; a reconciliation
            # failure must not make the whole refresh look like a no-op.
            logger.error(
                f"✗ GW retirement reconciliation failed: {e}", exc_info=True
            )
            await _record_reconciliation(session, log, {"error": str(e)[:500]})


async def gw_refresh_is_due(session) -> bool:
    """True if no completed GWOSC refresh exists within GW_REFRESH_STALE_AFTER.

    Only ``completed`` rows count: a failed or stuck "running" row is not a
    refresh, and a restart should retry rather than wait out the window.
    """
    result = await session.execute(
        select(func.max(IngestionLog.started_at)).where(
            IngestionLog.source == GW_SOURCE_NAME,
            IngestionLog.status == "completed",
        )
    )
    last = result.scalar()
    return last is None or datetime.now(timezone.utc) - last > GW_REFRESH_STALE_AFTER


async def refresh_gw_events_if_stale():
    """Startup catch-up for the weekly refresh: run it only if it is overdue."""
    try:
        async with async_session() as session:
            due = await gw_refresh_is_due(session)
    except Exception as e:
        # Unknown state: refreshing is cheap and idempotent, so err toward it.
        logger.warning(f"Could not check last GW refresh ({e}); refreshing anyway")
        due = True
    if not due:
        logger.info("GW refresh not due on startup; the weekly slot will handle it")
        return
    await refresh_gw_events()


async def run_chime_ingestion():
    """Ingest the static CHIME/FRB Catalog 1 from VizieR.

    Catalog 1 is a one-off 2021 data release, so this runs on a monthly cron
    rather than every ingestion cycle. ``ChimeFRBIngestionService.ingest`` is
    idempotent (per-oid upsert), so the monthly run and the manual trigger are
    both safe to re-run at any time.
    """
    logger.info("Starting CHIME/FRB catalog ingestion...")
    async with async_session() as session:
        try:
            count = await chime_service.ingest(session)
            if count:
                logger.info(f"✓ CHIME/FRB ingestion complete: {count} FRBs upserted")
            else:
                logger.error("✗ CHIME/FRB ingestion stored nothing; see ingestion_log")
        except Exception as e:
            logger.error(f"✗ CHIME/FRB ingestion failed: {e}", exc_info=True)


async def run_fink_ingestion():
    """Ingest the latest Fink/ZTF live alerts into alerts_live.

    Scheduled daily at 10:00 UTC — after the ZTF observing night closes and
    Fink has finished classifying the night's alert stream.
    """
    logger.info("Starting Fink/ZTF live alert ingestion...")
    async with async_session() as session:
        try:
            count = await fink_service.ingest(session, trigger_source=TRIGGER_SCHEDULER)
            logger.info(f"✓ Fink ingestion complete: {count} alerts inserted")
        except Exception as e:
            logger.error(f"✗ Fink ingestion failed: {e}", exc_info=True)


async def run_lsst_ingestion():
    """Ingest the latest Fink/LSST (Rubin) live alerts into alerts_live.

    Scheduled every LSST_INGESTION_INTERVAL_SECONDS, not daily like ZTF and
    not inside the shared TNS/ALeRCE cycle -- see that constant's docstring
    and docs/lsst-ingestion-recovery.md for why: LSST's volume is bursty
    and an order of magnitude larger than either. A cycle that finds
    nothing new (e.g. while Rubin is not observing) completes normally via
    LsstFinkIngestionService.ingest's own exhausted-on-empty handling -- this
    is not treated as an error here or by check_stall(). A run can also be
    paused, waiting, partial or failed; ingestion_log says which.
    """
    logger.info("Starting Fink/LSST (Rubin) live alert ingestion...")
    async with async_session() as session:
        try:
            count = await lsst_service.ingest(session)
            logger.info(f"Fink/LSST ingestion run finished: {count} alerts inserted")
        except Exception as e:
            logger.error(f"✗ Fink/LSST ingestion failed: {e}", exc_info=True)


def start_background_scheduler():
    """
    Start the background ingestion scheduler.
    Called from FastAPI app startup.
    """
    global _scheduler

    if _scheduler is not None:
        logger.warning("Scheduler already running, skipping start")
        return _scheduler

    _scheduler = AsyncIOScheduler()

    # Run ingestion cycle at configured interval
    _scheduler.add_job(
        run_ingestion_cycle,
        "interval",
        seconds=settings.ingestion_interval_seconds,
        next_run_time=datetime.now(timezone.utc),  # Run immediately on start
        id="ingestion_cycle",
        name="TNS + ALeRCE Ingestion",
        replace_existing=True,
        **CYCLE_JOB_OPTIONS,
    )

    # Fink/ZTF live alerts — daily at 10:00 UTC (after ZTF night closes)
    _scheduler.add_job(
        run_fink_ingestion,
        "cron",
        hour=10,
        minute=0,
        timezone="UTC",
        id="fink_ingestion",
        name="Fink/ZTF Live Alert Ingestion",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=FINK_INGESTION_MISFIRE_GRACE_SECONDS,
    )

    # Fink/LSST (Rubin) live alerts -- see LSST_INGESTION_INTERVAL_SECONDS's
    # docstring for why this interval, not ZTF's daily cron or the shared
    # TNS/ALeRCE cycle. Runs once immediately on start too, so a restart
    # doesn't wait a full interval before catching up.
    _scheduler.add_job(
        run_lsst_ingestion,
        "interval",
        seconds=LSST_INGESTION_INTERVAL_SECONDS,
        next_run_time=datetime.now(timezone.utc),
        id="lsst_ingestion",
        name="Fink/LSST (Rubin) Live Alert Ingestion",
        replace_existing=True,
        **CYCLE_JOB_OPTIONS,
    )

    # CHIME/FRB Catalog 1 — static 2021 release, refresh monthly (1st, 03:00 UTC).
    # An idempotent manual trigger is also exposed at POST /api/ingest/chime/trigger.
    _scheduler.add_job(
        run_chime_ingestion,
        "cron",
        day=1,
        hour=3,
        minute=0,
        timezone="UTC",
        id="chime_ingestion",
        name="CHIME/FRB Catalog Ingestion",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=CHIME_INGESTION_MISFIRE_GRACE_SECONDS,
    )

    # Re-seed GW events from GWOSC weekly to pick up new catalog releases.
    # A cron slot, not an interval: an interval is measured from process
    # start, so every restart pushed the next run a full week out.
    _scheduler.add_job(
        refresh_gw_events,
        "cron",
        day_of_week="fri",
        hour=23,
        minute=20,
        timezone="UTC",
        id="gw_refresh",
        name="GWOSC GW Event Refresh",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=GW_REFRESH_MISFIRE_GRACE_SECONDS,
    )
    # One-shot on startup (no trigger = run now): catch up only if overdue.
    _scheduler.add_job(
        refresh_gw_events_if_stale,
        id="gw_refresh_startup",
        name="GWOSC GW Event Refresh (startup catch-up)",
        replace_existing=True,
        misfire_grace_time=GW_REFRESH_STARTUP_MISFIRE_GRACE_SECONDS,
    )

    # Keep-alive: run SELECT 1 every 4 minutes to keep the DB connection pool warm
    _scheduler.add_job(
        keepalive_ping,
        "interval",
        seconds=240,
        id="db_keepalive",
        name="Database Keep-alive",
        replace_existing=True,
    )

    _scheduler.start()

    logger.info("=" * 60)
    logger.info("Background ingestion scheduler started")
    logger.info(f"Interval: {settings.ingestion_interval_seconds}s ({settings.ingestion_interval_seconds / 60:.1f} minutes)")
    logger.info("Jobs scheduled:")
    logger.info("  - TNS ingestion (primary discovery)")
    logger.info("  - ALeRCE enrichment (light curves + ML)")
    logger.info("  - SIMBAD cross-matching")
    logger.info("  - Fink/ZTF live alert ingestion (daily 10:00 UTC)")
    logger.info(
        f"  - Fink/LSST (Rubin) live alert ingestion "
        f"(every {LSST_INGESTION_INTERVAL_SECONDS}s / "
        f"{LSST_INGESTION_INTERVAL_SECONDS / 60:.1f} min)"
    )
    logger.info("  - CHIME/FRB catalog ingestion (monthly, 1st 03:00 UTC)")
    logger.info("  - GWOSC GW event refresh (Fridays 23:20 UTC; startup catch-up if >8 days stale)")
    logger.info("  - Database keep-alive ping (every 4 min)")
    logger.info("=" * 60)

    return _scheduler


def stop_background_scheduler():
    """
    Stop the background scheduler.
    Called from FastAPI app shutdown.
    """
    global _scheduler

    if _scheduler is not None:
        logger.info("Stopping background scheduler...")
        _scheduler.shutdown()
        _scheduler = None
        logger.info("✓ Scheduler stopped")


def main():
    """
    Standalone scheduler runner (for testing).
    In production, use start_background_scheduler() from FastAPI app.
    """
    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
    )

    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        run_ingestion_cycle,
        "interval",
        seconds=settings.ingestion_interval_seconds,
        next_run_time=datetime.now(timezone.utc),
        id="ingestion_cycle",
        name="TNS + ALeRCE Ingestion",
        **CYCLE_JOB_OPTIONS,
    )

    logger.info(f"Standalone scheduler starting (interval: {settings.ingestion_interval_seconds}s)")
    scheduler.start()

    try:
        asyncio.get_event_loop().run_forever()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped")
        scheduler.shutdown()


if __name__ == "__main__":
    main()
