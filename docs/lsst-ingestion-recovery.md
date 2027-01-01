# LSST ingestion: bounded retries, cluster recovery, and stall visibility

This note documents the investigation behind three fixes to `backend/app/ingestion/lsst_service.py`'s pagination and retry design, plus the real evidence each one is based on. It's the reference for anyone revisiting `MAX_WINDOW_SPAN`, `CLUSTER_FETCH_SIZE`, `_fetch_cluster`, `check_stall`, or the still-open LSST scheduler interval decision. Verified 2026-08; the closing section was updated 2026-11 after Rubin resumed delivering alerts.

## The window-growth bug (MAX_WINDOW_SPAN)

`ingest()`'s cursor design intends a "partial" cycle to retry an identical window next time, at bounded cost. That was broken: `window_start_dt` correctly stayed pinned to the last true `"completed"` run, but `window_stop_dt` was unconditionally `datetime.now(timezone.utc)` on every cycle. So a stalled retry's window grew wider every single cycle instead of staying fixed — the opposite of bounded-cost retry. The same gap applies to the very first run (`DEFAULT_LOOKBACK_HOURS` back) and to resuming after any long dormancy, not only to partial-retry loops.

The fix: `window_stop_dt = min(now, window_start_dt + MAX_WINDOW_SPAN)` (since 2026-12-29, `now - SETTLE_DELAY` instead of `now`; see below). A no-op when caught up; a hard per-cycle bound otherwise, applied uniformly to the scheduled job and to the manual trigger route (`POST /api/ingest/lsst/trigger`), which has no cadence of its own.

`MAX_WINDOW_SPAN` must stay strictly larger than whatever interval the LSST job runs on (enforced by an assertion in `scheduler.py`) — otherwise ordinary scheduler jitter would trip the cap on every healthy cycle, not just genuine catch-up.

### Real burst data behind the 30-minute value

Re-bucketing a real `most_likely_sn` pull for the busiest known night (2026-07-14) at 15-minute resolution found the worst single window carried **8,342 alerts**, 83% of the 10,000 that 20 pages of 500 could hold at the time. (The limit is now 60 pages, and a page no longer always moves on by 500 alerts; see "Alerts lost at page boundaries" below.) An hourly average across the same night looked far safer (~4,323/cycle) and would have hidden this. `MAX_WINDOW_SPAN` is set to 30 minutes — double the widest window this burst data actually covers — to keep steady-state cycles clear of the cap while still bounding catch-up cost. This value is provisional, tied to the scheduler interval decision below.

## The same-timestamp cluster problem (_fetch_cluster)

A single LSST visit can produce many alerts sharing one exact `r:midpointMjdTai`, and there's no finer-grained, unique, monotonic secondary sort key available from the API. An exposure that a page splits is fetched again by the next page (see "Alerts lost at page boundaries" below). That cannot work for an exposure that fills a page by itself, so `_fetch_tag_window` detects the case where an entire full page shares one timestamp (a strong signal that instant's true cluster size exceeds `PAGE_SIZE`).

Originally this just gave up (marked the tag not-exhausted, logged an error). That's an incomplete fix on its own: retrying the *identical* window deterministically re-triggers the same cluster every time — not a temporary partial, a permanent stop for that tag (and, before `MAX_WINDOW_SPAN`, for the other four tags too, since they share one cursor).

The fix is `_fetch_cluster`: a targeted follow-up request for exactly that one timestamp, using a narrow bracket and a much higher fetch size (`CLUSTER_FETCH_SIZE=5000`) than normal paging (`PAGE_SIZE=500`). If that recovers the full cluster uncapped, pagination continues past it instead of stalling. Only if even that generous fetch is itself capped does the tag fall back to the original not-exhausted behavior.

### Verified, not assumed: cluster size and bracket width

- **Confirmed live**: a real cluster of **2,288** `most_likely_sn` alerts at one exact timestamp (2026-07-14). `CLUSTER_FETCH_SIZE=5000` gives ~2.2x headroom over this.
- **Bracket width (+/-2s)**: verified against real gap data, not assumed safe. Minimum gaps between distinct visit timestamps were checked across 2 tags (`most_likely_sn`, `in_tns`) and up to 4 nights (20260707/09/13/14) and were consistently **~37 seconds, never under 5s** — roughly 9x margin below the smallest gap ever observed. This reads as LSST's underlying visit cadence (exposure + readout + slew) rather than a coincidence specific to the one cluster first found, since every tag samples from the same stream of visits.
- Even if a future gap were narrower than expected, `_fetch_cluster` filters its bracket response down to the exact target timestamp, so a contaminated bracket can only produce a false "still capped" (safe fallback), never silent data loss.

## Stall visibility (check_stall / GET /api/ingest/lsst/status)

A cluster larger than `CLUSTER_FETCH_SIZE` — or any other cause of a sustained stall — would otherwise only be visible in log lines. `check_stall()` reports when the last `STALL_THRESHOLD_CYCLES` runs are all `"partial"` with an identical `window_start`. This check is only meaningful *because* `MAX_WINDOW_SPAN` makes that window genuinely stable across repeated failures; before that fix, "identical window" could never occur, so an equivalent check would never have fired even on a real stall.

**First design, rejected**: surface it through the existing `GET /api/health/ping` (reasoning: the deployed UptimeRobot monitor already polls that exact URL, and a new endpoint needs external dashboard configuration this codebase can't make happen). Two problems killed this:

1. A body-only signal (status always 200, stall state only in JSON) would only make the data available for manual inspection, not actually alert anyone — it doesn't meet "capable of noticing this failure mode."
2. Making `/ping` return 503 on a stall to fix (1) creates a worse problem: `render.yaml` doesn't set `healthCheckPath` explicitly, but other settings (`DATABASE_URL`, `CORS_ORIGINS`) are marked `sync: false`, meaning they're managed in the Render dashboard, outside this repo — so whether Render's own liveness/restart check is pointed at `/api/health/ping` can't be confirmed from the codebase alone. A stuck LSST ingestion cursor is not something restarting the process fixes; if Render's restart logic is wired to this path, this design would cause pointless restarts on every stall.

**Final design**: `GET /api/health/ping` stays exactly as it always was — pure liveness, always 200 if the process can respond, no DB query, no LSST awareness at all. The stall signal instead lives on its own path, `GET /api/ingest/lsst/status` (no admin key required — read-only, not sensitive), which returns **503 when genuinely stalled, 200 otherwise**. UptimeRobot can point a *second*, separate monitor at this path if genuine alerting is wanted, without any risk to whatever's watching `/ping` for liveness. This also means which UptimeRobot monitor mode (status vs. keyword) is configured no longer matters for `/ping` at all — only the new endpoint's own monitor, if one is ever added, needs to care.

## Asking too early (SETTLE_DELAY)

Until 2026-12-29 every window ended at the current time. The window filters on observation time (`r:midpointMjdTai`), and Fink receives an alert some minutes after it was observed. So each run asked for alerts that had not arrived yet, found the window "fully drained", moved the cursor past them and never asked again.

### Evidence

2,824 alerts that Fink holds now (tags `in_tns` and `extragalactic_new_candidate`, 13 windows from 2026-12-26 03:56 UTC) were compared with what production saved. It had saved 1,310 of them, 46%. By how old an alert was when it was asked for:

| age when asked | saved |
|---|---|
| 1 to 7 min | 0% |
| 7 to 10 min | about 55% |
| 10 to 11 min | 87% |
| 11 to 14 min | 94 to 96% |

Over 30 days of normal 15-minute windows, nothing observed in the last 3 minutes before a request was ever saved, so this was not a one-off.

In a separate sample of 800 alerts observed on 2026-12-26 before 08:00 UTC (400 `most_likely_sn`, 200 `in_tns`, 200 `extragalactic_new_candidate`), Rubin itself finished processing each alert 1.9 to 3.5 minutes after observing it (`r:timeProcessedMjdTai` minus `r:midpointMjdTai`). So most of the delay happens after that step. `r:timeProcessedMjdTai` is stored with each alert for later checks.

### Limits of this evidence

- It is one night and two of the five tags. `most_likely_sn`, by far the largest, was not compared.
- Three of the 13 windows hit the 500-row cap of the comparison, so they are incomplete.
- It shows that the delay often passes 10 minutes. **It does not show the longest delay**: at 11 to 14 minutes 4 to 6% were still missing, and nothing older was sampled.

### The fix

`window_stop_dt = min(now - SETTLE_DELAY, window_start_dt + MAX_WINDOW_SPAN)`, with `SETTLE_DELAY` at 45 minutes. That is a cautious choice from the sample above, not a measured maximum.

- **An alert that reaches Fink more than 45 minutes after it was observed is still missed**, silently. After a pause or a catch-up the effective delay is longer, never shorter.
- A Rubin alert now appears on the site about 45 to 60 minutes after it was observed, at the earliest.
- When the cursor is already newer than `now - SETTLE_DELAY`, there is nothing to ask for. The run is logged as `"waiting"`, Fink is not called and the cursor does not move. This happens for up to about an hour after the change is first deployed. `check_stall()` ignores these runs, and they do not count as a check in `GET /api/alerts/live/status`.
- Alerts missed before this fix are not recovered by it.

## Alerts lost at page boundaries (PAGE_OVERLAP)

Fixed 2027-01-01. Until then, busy nights silently lost alerts. On the night of 2027-01-01 UTC production saved 19,624 of the 21,116 alerts Fink has; 1,492 were missing. Every affected run was logged `"completed"`.

### Why

`_fetch_tag_window` pages backward in time, 500 alerts per page, and used the oldest timestamp on a full page as the next page's `stopdate`. All alerts of one exposure share a timestamp, and Fink's `stopdate` is exclusive. So when a page ended partway through an exposure, the next page left out the rest of that exposure, and the window was still reported as fully drained.

- All 1,492 missing alerts have the same timestamp as the last alert on some full page.
- Running the old code again hours later missed the same 1,492, so they were not late arrivals.
- Ending the next page one second later recovered 1,492 of 1,492.

**`SETTLE_DELAY` did not cause this and does not fix it.** That delay is about alerts that had not reached Fink yet. These alerts were at Fink and were skipped by the paging.

### The fix

- Each page's `stopdate` is now `PAGE_OVERLAP` (1 second) after the oldest timestamp on the previous page, so the exposure the previous page ended in is returned again in full. Repeats are dropped by `r:diaSourceId` before anything reaches the database.
- If a full page would leave the cursor where it was or move it forward, paging stops and the tag is reported as not drained. The run is then `"partial"` and the same window is retried.
- A page that ends at the very start of the window no longer counts as the end, because it may have split the exposure there.
- `MAX_PAGES_PER_TAG` went from 20 to 60. With the overlap, a page may move on by only one exposure. Paging replayed over the real `most_likely_sn` timestamps of 2026-07-14 (41,631 alerts, 00:00 to 12:00 UTC) needs up to 18 pages for a 15-minute window and up to 25 for a 30-minute one; without the overlap it was 11 and 16. At 20, such a 30-minute window would have been retried forever. Exposures about 37 seconds apart give about 49 in 30 minutes.

### Getting past a recovered exposure (FINK_DATE_MARGIN)

After `_fetch_cluster` recovered an exposure of 500 or more alerts, the next page's `stopdate` was set 1 microsecond before that exposure. Fink's date filters are not that exact. Sometimes it returned the same exposure again, paging stopped as described above, and the tag was reported as not drained. Every retry did the same, so all Rubin ingestion would have stayed stuck on that window. The 1 microsecond step is older than `PAGE_OVERLAP`.

Measured on `most_likely_sn`, 2026-07-14, 20 exposures of 500 or more alerts:

| stopdate before the exposure | exposure still returned |
|---|---|
| 1 microsecond | 3 of 20 |
| 10 microseconds to 5 milliseconds | 0 of 20 |

With `PAGE_OVERLAP` and the 1 microsecond step, the 30-minute windows starting 04:00 and 05:30 UTC that night never completed. 00:00 to 12:00 UTC returned 24,332 alerts.

The step is now `FINK_DATE_MARGIN`, 1 millisecond. Every window completes and all 41,631 alerts are returned, with at most 28 requests per window. Exposures that night were at least 37 seconds apart, so the step cannot skip one.

### Startdates

The same margin is now taken off each window's `startdate`, for two reasons.

**A `startdate` on a round time loses many alerts.** Fink leaves out every alert whose MJD begins with all the digits of the `startdate`'s MJD. At exactly 06:00:00 UTC on 2026-07-14 (MJD 61235.25) it returned nothing before 06:14:24 (61235.26); 1 millisecond earlier or later it returned everything. Half-hour windows on round times therefore returned 36,278 alerts for that night instead of 41,631. Production windows start at a time with microseconds, where this loses practically nothing. Anyone comparing against Fink by hand should avoid round start times.

**An exposure can fall between two windows.** One window's start is the previous window's stop, and for 8 of 13 exposures checked there was a moment, within 3 microseconds of the exposure, at which Fink left it out of both. A run boundary landing on such a moment is very unlikely, and no alert is known to have been lost this way.

### Limits

- **Alerts missed on earlier nights are not recovered by this fix.** The cursor has already passed them. Only 2027-01-01 was compared with Fink, so the number lost on other nights is not known.
- Exposures less than 1 second apart that together hold more than 500 alerts stop the paging, and that window is retried without completing until someone steps in. The smallest gap seen is over 5 seconds.

## Storage guard

The database has a hard 500 MB limit (Supabase free plan) and was 203 MB on 2026-12-29. A stored Rubin alert takes about 0.85 KB including indexes, so one 41,000-alert night adds about 35 MB. Reaching the limit could affect the whole site, not just Rubin alerts.

Before each run, `ingest()` reads `pg_database_size(current_database())`. At or above `LSST_STORAGE_LIMIT_MB` (default 420) it fetches and stores nothing, logs the run as `"paused"` with the measured size, and leaves the cursor where it was. The first run with room again resumes from that point, catching up 30 minutes of observations per run. `GET /api/ingest/lsst/status` shows `"paused": true` and the reason, with HTTP 200, since this is not a stall. If the size cannot be read, the run goes ahead with a warning.

Limits of this guard:

- It only pauses Rubin ingestion. Every other source keeps writing, and it deletes nothing.
- It does not clear by itself. Someone has to free space or raise the limit. Deleting or shrinking rows does not reduce the measured size until the space is returned to the system (for example with `VACUUM FULL`).
- It checks once, before a run. The busiest hour on record held 17,293 `most_likely_sn` alerts, about 15 MB, and a run covers half an hour, so one run fits in the gap between 420 and 500.

## The scheduler interval decision (still open)

Per-tag volume, gathered live against the two highest-volume nights on record (`20260713`: 744,559 total alerts; `20260714`: 473,344 total alerts):

| tag | count (one night) |
|---|---|
| `most_likely_sn` | 41,207 (uncapped; needed `n=60000`) |
| `sn_near_galaxy_candidate` | 0 on two nights, 2,000+ (capped) on a third |
| `extragalactic_new_candidate` | 1,205 |
| `in_tns` | 871 |
| `extragalactic_lt20mag_candidate` | 65 |

`most_likely_sn` dominates: ~5,574 alerts/hour average across a ~7.4-hour observing session, peaking at 17,293 in the single busiest hour and 8,342 in the single busiest 15-minute window (see above). A daily or hourly cadence would routinely exceed the per-cycle cap on busy nights; a 15-minute provisional interval (`scheduler.py`'s `LSST_INGESTION_INTERVAL_SECONDS`) keeps the worst known case at 18 of the 60 pages allowed. This is provisional pending final confirmation, and `MAX_WINDOW_SPAN` must be revisited together with it if it changes.

## Recovery: Rubin is delivering alerts again

Rubin Observatory's summit was evacuated 2026-07-14 due to a record-breaking storm. Fink's LSST deployment recorded no night past 2026-07-14 (confirmed live via `GET /api/v1/statistics` on 2026-08-04, and consistent with the 2026-07-24 community status update). That was a real, documented closure upstream, not a Fink/API failure.

**Alerts resumed on 2026-10-30.** Production holds 2,122 `lsst_fink` alerts from that one night (detected 00:23 to 03:16 UTC) and none since, as of 2026-11-04. As before, alerts only exist while Rubin is observing, so a quiet stretch of nights is an expected upstream state rather than an ingestion fault.
