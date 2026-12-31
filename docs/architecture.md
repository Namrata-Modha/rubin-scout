# Architecture

## System Overview

Rubin Scout is a downstream alert processing tool that ingests transient discoveries from the IAU Transient Name Server (TNS), enriches them with machine learning classifications from ALeRCE and catalog cross-matches from SIMBAD, and serves them through a secured REST API and interactive dashboard. It also lists gravitational wave events from GWOSC. Code to search for their optical counterparts exists, but it cannot run yet because no sky maps are ingested.

```
                ┌──────────────────────────────────────────┐
                │             UPSTREAM SOURCES              │
                │                                          │
                │  TNS ────────┐    LIGO/GWTC ──┐          │
                │  (daily CSV)  │    (GW events) │          │
                │              │                 │          │
                │  ALeRCE ─────┤    (enrich ML)  │          │
                │  (REST API)  │                 │          │
                │              │                 │          │
                │  SIMBAD ─────┘    (cross-match)│          │
                └──────────────┼──────────────────┼──────────┘
                               │                 │
                               ▼                 ▼
                ┌──────────────────────────────────────────┐
                │          BACKEND (FastAPI)                 │
                │                                          │
                │  ┌─────────────┐  ┌──────────────────┐   │
                │  │ Ingestion   │  │ GW Cross-Match   │   │
                │  │ TNS → primary│  │ (inactive: needs  │   │
                │  │ ALeRCE → ML  │  │  sky maps)        │   │
                │  │ SIMBAD → xmatch│ │                  │   │
                │  └──────┬──────┘  └────────┬─────────┘   │
                │         │                  │             │
                │  ┌──────┴──────────────────┴─────────┐   │
                │  │       Security Layer               │   │
                │  │  Rate limiting (slowapi)           │   │
                │  │  Input validation (Pydantic)       │   │
                │  │  Admin API key (write endpoints)   │   │
                │  │  OWASP security headers            │   │
                │  │  Request size limiting              │   │
                │  └──────┬────────────────────────────┘   │
                │         │                                │
                │  ┌──────┴──────┐                         │
                │  │ PostgreSQL  │                         │
                │  │ + PostGIS   │                         │
                │  │ (Supabase)  │                         │
                │  └─────────────┘                         │
                └──────────────┬───────────────────────────┘
                               │
                ┌──────────────┴───────────────────────────┐
                │          FRONTEND (React)                  │
                │                                          │
                │  Dashboard ─── GW Events ─── Alert Detail │
                │  Sky Map      Cross-Match    Light Curve   │
                │  Card Grid    Candidates     Probabilities │
                │                                          │
                │  cosmos.js (translation layer)            │
                │  "SNIa" → "Exploding white dwarf 💥"      │
                └──────────────────────────────────────────┘
```

## Data Flow (Detailed)

**Primary Source: TNS Daily CSV**

Every 15 minutes, the ingestion scheduler runs one shared cycle: TNS, then ALeRCE, then SIMBAD. The TNS step fetches the previous day's TNS CSV file once: it asks every cycle until a file is stored, then not again. The other 6 days of the past week are checked too, because TNS sometimes publishes no file for a day. At most one of those older dates is tried per cycle, and each at most once every 6 hours. Whether TNS ever publishes a missing file later is not known. A date still missing after 7 days gets one `gave_up` row in `ingestion_log` and one warning, and is not requested again automatically; `POST /api/ingest/tns/seed` can still fetch it. An older file only adds missing objects and fills empty fields, so it never replaces newer values. Once a file is stored it is not downloaded again, so a correction that TNS makes to the same file afterwards is not picked up. TNS provides spectroscopically confirmed transient discoveries with precise sky coordinates, discovery dates, redshifts, and human-verified classifications.

**Enrichment Layer 1: ALeRCE ML Classifications**

For objects without spectroscopic classifications or to add probability distributions, the system queries ALeRCE's REST API for machine learning classifications. ALeRCE runs two classifiers on ZTF alerts:
- **Stamp classifier** (fast, image-based)
- **Light curve classifier** (slower, uses full photometric history)

The system stores the full probability vector, not just the top prediction, allowing users to assess classification confidence.

**Enrichment Layer 2: Light Curves**

For each object, the system attempts to fetch light curve data (photometry) from both TNS (via API) and ALeRCE. Light curves are stored as individual detections in a time-series table for efficient retrieval.

**Enrichment Layer 3: SIMBAD Cross-Matching**

Each cycle cross-matches the 50 newest unenriched objects against SIMBAD within 5 arcseconds to identify known astronomical associations (galaxies, AGN, known variables, etc.). The nearest object is stored, together with its real angular separation computed from the two positions. The object type is null when SIMBAD gives none; rows matched while the type could not be fetched were stored as `unknown`, and the API returns those as null. Rows matched before this was fixed stored a placeholder 0.0 and have not been backfilled.

The SIMBAD step is bounded so it can never stall the cycle: each call is capped at 15 seconds, the whole step at a 300-second budget, and the step stops after 3 failures in a row. Database transactions are kept short (one commit per matched object), and the cycle job runs with `max_instances=1` and `coalesce` so it never overlaps itself. Between 2026-10-28 and 2026-11-03 the cycle ran every 2 hours instead of every 15 minutes because the SIMBAD step had no working timeout; that is fixed.

Each lookup is one ADQL request to SIMBAD's TAP service. A follow-up planner lookup gets 18 seconds in total across both hosts, then reports SIMBAD as unavailable.

SIMBAD is queried at `simbad.cds.unistra.fr` by default and falls back to the mirror `simbad.harvard.edu` when the first host stops answering. The primary host is set with `SIMBAD_SERVER`. As of 2026-11, CDS cannot be reached from the Render deployment, so production matches should come from the Harvard mirror.

**Storage**

All data flows into PostgreSQL with PostGIS for spatial indexing. The `objects` table contains one row per transient with position, classification, and cross-match results. The `detections` table contains individual brightness measurements forming each object's light curve.

## Rubin Alert Page: Images and History

A Rubin alert page needs more than the stored alert, so three read-only routes fetch the rest when someone opens it. They work for Rubin alerts only (404 for ZTF and unknown alerts), and nothing they fetch is stored in the database.

| Route under `/api/live-alerts/live/{external_id}` | Source | Limit per address | Cached by the browser |
|---|---|---|---|
| `/images/{kind}`: `science`, `template` or `difference` | Fink `/cutouts` | 180 a minute | 1 day |
| `/sky` | Digitized Sky Survey, CDS hips2fits, 0.2 degrees wide | 60 a minute | 1 day |
| `/history` | Fink `/sources` | 60 a minute | 15 minutes |

Besides the alert itself, one page view makes five requests: three images, one star field and one history. Each limit therefore allows 60 pages a minute, the same as the alert's own route.

**Not an open proxy.** Each route looks the alert up first and sends out only the ID, object ID or position stored in our database. Nothing a caller types reaches Fink or CDS.

**Slow services.** The database connection is given back before the outside service is asked. Fink gets 10 seconds and CDS 15. A network error, 429, 502, 503 or 504 is retried once; a timeout is not, because the visitor has already waited. A failure is a 502 with `no-store`, and the reason goes to the log. Fink answers an unknown alert with 200 and an empty PNG, so an answer is only passed on if it starts like a real PNG or JPEG; otherwise it is a 404. There is no cache on the server, so every visitor's first view of an alert asks Fink again.

**The fair-comparison rule.** Rubin's flux is the difference from an older photo (the template), and Rubin has replaced its templates. Fluxes measured against two different templates are not on one scale: object 313677513720594474 seems to fall from about +45,000 to -22,000 nJy in the z filter, and that is the template changing. So for each filter, `/history` returns only the detections with the same template (version, and first, mean and last date) as that filter's newest detection. Detections before about mid-November 2026 have no template details at Fink and are always left out. `r:templateFlux` is not used to correct anything, because it varies from night to night for the same template. `not_comparable` counts what was left out, and `unusable` counts rows with a missing time, filter, flux or error.

**Trends.** For each filter, every observing night becomes one median flux with an error. A change between two nights counts as real only if it is more than 3 times their combined error and more than 10% of the earlier night's value. The first and last nights decide between `brightening`, `fading` and `steady`.

Every night in between is then tested. One that is really brighter than both the first and the last night is a candidate for a peak; one that is really fainter than both is a candidate for a dip. A turn is confirmed by any one of these:
- the filter has two or more candidate nights of that kind;
- one candidate night passes a stricter test on both sides: more than 5 times the combined error and more than 25%;
- another filter has a candidate of the same kind, and the most extreme candidate nights of the two are within 3 days of each other.

The 5 and the 25% are this project's choice, from a sample of 347 real objects (705 filters with a trend) in December 2026. They are not a published standard.

A confirmed peak is `peaked`, a confirmed dip `dipped`, and both together `varied`. `peaked` and `dipped` come with `turn_night` and `turn_flux_ujy`, from the most extreme candidate night. If nothing is confirmed but there are candidates, a filter that ended fainter with only peak candidates is still `fading`, one that ended brighter with only dip candidates is still `brightening`, and anything else is `unclear`. `peaked`, `dipped`, `varied` and `unclear` have no `percent_change`, because one percentage cannot describe a turn or an uncertain change. Fluxes are compared as they are, also below zero: higher is always brighter. A night runs from 12:00 to 12:00 UTC, which is Rubin's own convention (`day_obs`): 12:00 UTC is morning in Chile, while midnight UTC falls in the middle of an evening's observing. The nights are named after the evening in Chile, so the page shows the UTC date of the sightings instead, often a day later.

Limits:
- The errors are the ones Rubin gives for each sighting, and they may be too small. If the real scatter from night to night is larger, a false turn is still possible, even a confirmed one.
- A turn smaller than the threshold is missed.
- A peak or dip between nights with no sightings is missed.
- Nothing is known from before the first comparable night.
- An unconfirmed bump in a filter that still counts as `fading` or `brightening` is not mentioned on the page.

**IDs are strings** in these answers. They have 18 digits, more than a JavaScript number can hold exactly.

## Security Architecture

Security is layered, not bolted on. Every request passes through multiple checks.

**Rate Limiting.** slowapi with in-memory storage. Defaults: 60 req/min for reads, 30/min for spatial queries, 10/min for writes, 5/min for seed endpoints. Returns 429 with Retry-After header.

**Client address.** Rate limits are per client address. `X-Forwarded-For` is a header any client can send, so it is not trusted by default: the limiter uses the socket peer, and `TRUSTED_PROXY_HOPS=N` makes it use the Nth entry from the right, the one added by a proxy we run. uvicorn is started with `--no-proxy-headers` so it cannot rewrite the peer from that header first. Behind a proxy, leave the setting at 0 only until you have checked what the host sends with the admin-only `GET /api/health/client-ip`; at 0 every visitor behind the proxy shares one limit.

**Chat assistant.** `POST /api/ask` allows 10 requests a minute and 60 an hour per client address. It also has a daily budget, `ASK_DAILY_LIMIT` (default 300 accepted questions per UTC day), and a kill switch, `ASK_ENABLED`. Over the budget or switched off, it answers normally with "The assistant is busy right now. Please try again later." The daily counter is held in memory, so it resets when the server restarts. Before any model call, a deterministic check looks for first-person suicide or self-harm intent; on a match the visitor gets a fixed caring message pointing to 988 (Canada and the US), 911 or local emergency services and findahelpline.com, with no embedding or model call and nothing logged or stored. That check runs before the budget and the kill switch, so it always applies.

**Input Validation.** All inputs validated before reaching the database:
- Object IDs validated against TNS/ZTF naming patterns
- GW superevent IDs validated against LIGO pattern (`(GW|S)\d{6}[a-z]?`)
- Classification filters checked against an allowlist of valid classes
- Subscription emails validated with regex, webhook URLs format-checked
- `filter_config` JSON keys validated against an allowlist
- All strings have length limits

**Admin API Key.** Write endpoints (create/update/delete subscriptions, seed GW events) require an `X-API-Key` header in production. In development, all endpoints are open. The key is stored as `ADMIN_API_KEY` environment variable and compared using constant-time `secrets.compare_digest` to prevent timing attacks.

**Security Headers.** Every response includes: X-Content-Type-Options: nosniff, X-Frame-Options: DENY, X-XSS-Protection: 1; mode=block, Referrer-Policy: strict-origin-when-cross-origin, Permissions-Policy restricting camera/mic/geolocation.

**CORS.** Restricted to configured origins only. Methods limited to GET/POST/PATCH/DELETE. Headers limited to Content-Type and X-API-Key. Credentials disabled.

**Request Size.** A 64 KB request-body limit prevents oversized payloads. A declared oversize `Content-Length` is refused immediately, and the bytes actually received are counted too, so chunked bodies and clients that misstate the length are also stopped (HTTP 413).

**Database.** Supabase with Row Level Security enabled on `subscriptions` and `ingestion_log` tables. All queries use SQLAlchemy ORM or parameterized `text()` queries (no string concatenation).

## Database Design

Seven tables, designed around two core entities: **Objects** (astronomical sources) and **Detections** (brightness measurements).

**objects** -- One row per unique transient. Contains sky position (RA/Dec + PostGIS geography for spatial indexing), classification (from TNS spectroscopy or ALeRCE ML), and SIMBAD cross-match results.

**detections** -- Individual brightness measurements forming each object's light curve. Indexed by (oid, detection_time DESC) for fast light curve retrieval. Includes `rb` (Real/Bogus) score for quality filtering. Two unique indexes stop the same detection being stored twice: (oid, candid) for rows with a candid, and (oid, mjd, fid, band) for rows without one, such as TNS photometry and CHIME/FRB bursts.

**classification_probabilities** -- Full probability vector from ALeRCE's classifiers, not just the top prediction. Unique constraint on (oid, classifier_name, class_name).

**gw_events** -- LIGO/Virgo gravitational wave events with one type label (BNS, NSBH or BBH) derived from the component masses, or none when the masses are not measured, skymap URLs, and human descriptions.

**gw_candidates** -- Optical counterpart candidates linked to GW events via cross-matching. No new rows are produced until sky maps are ingested.

**subscriptions** -- Notification filter configs stored as JSONB. RLS enabled.

**ingestion_log** -- Tracks ingestion runs for monitoring and deduplication. RLS enabled.

## Gravitational Wave Cross-Matching

**Not active yet.** No skymaps are ingested, so no GW event carries a sky position or credible area. Until they are (see `docs/gw-skymaps.md`), the "Search for optical counterparts" button is disabled and `POST /api/gw/events/{id}/crossmatch` returns HTTP 422 for every GW event.

Once an event has a sky position, the search will:

1. Load the event's sky position (RA/Dec centroid) and 90% credible area
2. Estimate the effective search radius from the credible area (r = sqrt(area/pi))
3. Define a time window (7 days before to 30 days after the GW event)
4. Query PostGIS for all objects within the search radius AND time window
5. Store candidate associations in `gw_candidates` table
6. Return results with angular distances and "in 90% region" flags

There is no time-only fallback: an event without a sky position gets the 422, not a list of transients that merely happened around the same time.

**Follow-up planner:** `GET /api/ilmt/followup` compares a position with the GW events of the previous 30 days. Only events whose sky region was compared and contains the position go in `gw_coincidence`. Events with no sky position, which today is all of them, go in `gw_not_compared`. Both lists are newest first. Events with `retired_at` set are in neither.

The planner gives no verdict. Its `database_matches` are a cone search of the `objects` table, without the CHIME/FRB rows (their positions are only known to arcminutes). ZTF is not queried and `alerts_live` (the Fink alerts) is not searched, so an empty list does not mean that nothing was detected there.

**Fast radio bursts** are not matched against GW events, by time or by position.

**Refresh schedule:** the GW catalog is refreshed from GWOSC by a weekly cron job, Fridays at 23:20 UTC. On startup a catch-up refresh runs only if the last completed refresh is more than 8 days old. The scheduled jobs, except the 4-minute keep-alive, have explicit misfire grace times, so a run that fires late because the scheduler woke late or the event loop was busy still happens. Jobs are held in memory, so a slot that passes while the process is down is not replayed; the GW catch-up checks the last completed run on startup instead.

## Cosmos Translation Layer

The frontend's `cosmos.js` module transforms raw astronomy data into accessible language:

- Classification codes mapped to names, emoji, one-line summaries, and full descriptions
- Timestamps formatted as relative time ("3 days ago") and human dates
- Each alert gets a generated summary sentence combining type, location, and observation history

The constellation is not computed in the browser. It is worked out on the server from the object's RA and Dec using the 88 official IAU constellation boundaries (via astropy), and a position extremely close to a border can fall in the neighbouring constellation.

This is the design philosophy that differentiates Rubin Scout from technical broker interfaces.

## Deployment Stack

**Local development:** Docker Compose for PostgreSQL. Backend and frontend run directly with hot-reload. `start.bat` / `stop.bat` for one-click Windows operation.

**Production:**
- **Supabase** (US East) -- PostgreSQL 17 with PostGIS. Free tier, no expiry.
- **Render** -- Free Python web service for FastAPI backend. Auto-deploys from GitHub.
- **Vercel** -- Free frontend hosting. Auto-deploys from GitHub.

Environment variables for production:
- `DATABASE_URL` -- Supabase connection string
- `APP_ENV` -- `production` (disables Swagger docs, enforces admin key)
- `CORS_ORIGINS` -- Vercel frontend URL
- `ADMIN_API_KEY` -- Generated token for write endpoints
- `VITE_API_URL` -- Render backend URL (frontend env var)
- `TNS_USER_ID`, `TNS_USER_NAME` -- TNS credentials for CSV downloads
- `TNS_BOT_ID`, `TNS_BOT_NAME`, `TNS_API_KEY` -- TNS bot credentials for API access (optional)
- `SIMBAD_SERVER` -- primary SIMBAD host, `simbad.cds.unistra.fr` (default) or `simbad.harvard.edu`; the other is the fallback

## API Design

FastAPI auto-generates OpenAPI docs at `/docs` (development only).

Key endpoints:
- `GET /api/alerts/recent` -- Paginated alerts with classification, time, and probability filters
- `GET /api/alerts/{oid}` -- Full object detail with light curve and probabilities
- `GET /api/alerts/conesearch/query` -- Spatial search by RA/Dec/radius
- `GET /api/live-alerts/live/{external_id}` -- One live Fink alert; for Rubin alerts also `/images/{kind}`, `/sky` and `/history`
- `GET /api/gw/events` -- All gravitational wave events
- `POST /api/gw/events/{id}/crossmatch` -- Optical counterpart search (returns 422 until sky maps are ingested)
- `POST /api/subscriptions` -- Create notification subscription (admin key in prod)

All coordinates use ICRS (J2000) in degrees. Time parameters accept hour-based lookback windows (max 87600 = 10 years). Pagination uses limit/offset.

## Future: Real-Time Kafka Streaming

Currently the system polls TNS daily and ALeRCE every 15 minutes via REST APIs. The roadmap includes:
- Kafka consumer for ALeRCE's real-time classified alert stream
- Pitt-Google Pub/Sub for LSST alerts when full survey operations begin
- Sub-second latency for new transient discovery to dashboard display

The infrastructure (message queue handling, async workers) is designed for this upgrade. The current polling approach works well for the scale of TNS discoveries (10-100 per day) and provides a stable foundation before adding real-time complexity.