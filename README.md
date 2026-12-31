# Rubin Scout

**Open-source multi-messenger astronomical alert platform.**

Rubin Scout aggregates transient detections from multiple sky surveys and gravitational wave catalogs into a single searchable database. It enriches each event with ML classifications, photometry, SIMBAD cross-matches, and observatory visibility windows, and exposes everything through a REST API and interactive dashboard.

Rubin Scout is designed for students, citizen scientists, and researchers new to time-domain and multi-messenger astronomy who want a single environment for exploring transient alerts, gravitational wave events, and optical follow-up planning — without needing separate subscriptions to professional broker infrastructure.

**Live:** https://rubin-scout.vercel.app  
**API docs:** https://rubin-scout.vercel.app/api/docs  
**Version:** v0.1

---

## Data Sources

| Source | What it provides | Cadence |
|--------|-----------------|---------|
| [Fink broker (ZTF)](https://fink-portal.org) | Live ZTF transient alerts: SN candidates, kilonova candidates, SLSN candidates, early SN Ia — classified by ML pipelines | Daily at 10:00 UTC |
| [Fink broker (LSST/Rubin)](https://lsst.fink-portal.org) | Live Rubin/LSST alerts, pulled through five Fink tags (`most_likely_sn`, `sn_near_galaxy_candidate`, `in_tns`, `extragalactic_new_candidate`, `extragalactic_lt20mag_candidate`); LSST has no kilonova or SLSN tag | Every 15 minutes, asking for alerts observed at least 45 minutes earlier |
| [IAU Transient Name Server](https://www.wis-tns.org) | Spectroscopically classified transients | Daily CSV + API |
| [ALeRCE](https://alerce.science) | ZTF light curves, g/r band photometry, ML classifications | Per ingestion cycle |
| [GWOSC / GWTC](https://gwosc.org) | Full GWTC catalog of GW events (GPS→UTC, all versions) | Weekly refresh (Fridays 23:20 UTC), plus a startup catch-up if the last run is over 8 days old |
| [SIMBAD](https://simbad.cds.unistra.fr) | Nearest catalog cross-match within 5 arcsec, with its real separation (CDS host with automatic fallback to the Harvard mirror; set with `SIMBAD_SERVER`) | Every 15-minute ingestion cycle |
| [Legacy Survey](https://www.legacysurvey.org) | Optical cutout images | On demand |
| [Fink broker (LSST/Rubin)](https://lsst.fink-portal.org), alert page | Rubin's own three images of an alert (new, older and difference) and the object's brightness history | On demand, not stored |
| [Digitized Sky Survey](https://archive.stsci.edu/dss/), through [CDS](https://alasky.cds.unistra.fr/hips-image-services/hips2fits) | Star field around a Rubin alert | On demand, not stored |
| [CHIME/FRB](https://www.chime-frb.ca) | Fast Radio Burst catalog (Catalog 1, 536 FRBs, with positional uncertainties) | Monthly refresh + manual trigger (`POST /api/ingest/chime/trigger`) |

---

## Features

**Transient alert browser**  
Paginated dashboard filtered by classification (SNIa, SNII, SNIbc, SLSN, TDE, KN, AGN, Blazar, QSO, CV/Nova, FRB), time window, and minimum ALeRCE classifier score (TNS and CHIME/FRB objects have no score, so it never hides them). Each object shows a Legacy Survey cutout, ZTF light curve, per-band photometry (g/r/i), SIMBAD association, and classification probability breakdown.

**Immersive all-sky view**  
The dashboard includes a first-person 3D star field rendered with Three.js — the camera sits at the origin looking outward, surrounded by 40,000+ background stars with a tilted Milky Way band. Real astronomical events are overlaid as emoji markers positioned at their true RA/Dec coordinates: transients (💥🌟⚡✨🌀💎🕳️🔔🔥🔦), gravitational wave events (🌊), and fast radio bursts (📡). Each marker glows in its classification colour. Controls: drag to look around, scroll to fly forward/back, click any event to navigate to its detail page. The view auto-rotates slowly and pauses on interaction.

**Live alert ingestion**
Rubin Scout polls the [Fink broker](https://fink-portal.org) REST API daily at 10:00 UTC
and ingests the latest ZTF transient alerts across four classification classes. Each
alert is stored in the `alerts_live` table with its sky position, Julian date, Fink
classification label, classifier probability score, and the payload fields the site
uses: 30 of the 85 Fink sends for a ZTF alert, and 31 of about 140 for a Rubin one.
The other fields are not kept (the list is in `backend/app/utils/alert_payload.py`).
Duplicate ingestion is prevented by a named unique constraint on `(source_id,
external_id)`; every insert uses `ON CONFLICT DO NOTHING` so reruns are safe.
Rows are retained indefinitely — `alerts_live` is an append-only detection log,
so each object's classification-score history is preserved. Including indexes, a ZTF
alert takes about 1.3 KB (14 MB a year at ~29 rows/day) and a Rubin alert about 0.85 KB
(35 MB for a single 41,000-alert night). Growth is slowed by storing fewer fields, not
by deleting rows, so it does not stop.

**Gravitational wave counterpart search**  
All public LIGO/Virgo/KAGRA events from GWTC (GWOSC) are ingested automatically, and the counterpart-search infrastructure — a PostGIS `ST_DWithin` query that finds optical transients within a skymap's credible region and persists them as candidates — is in place. However, sky-localization ingestion (parsing per-event skymaps into each event's centre and 90% area) is **not yet implemented**, so no ingested event currently carries localization. Until it lands, `POST /api/gw/events/{id}/crossmatch` returns **HTTP 422** (localization unavailable) rather than a spatially unfiltered candidate list. `GET /api/gw/events/{id}/candidates` reads any previously computed candidates.

The same gap applies to the follow-up planner (`GET /api/ilmt/followup`): it lists GW events from the 30 days before the observation, but with no sky position to compare they are returned separately, in `gw_not_compared`. Events that GWOSC no longer serves are left out. Fast radio bursts are not matched against GW events, by time or by position.

**Follow-up planner**  
`GET /api/ilmt/followup` reports what was checked for a sky position and gives no verdict. `database_matches` is a cone search of Rubin Scout's own objects table, a limited selection of TNS and ALeRCE objects: ZTF is not queried, the live Fink alerts are not searched, and CHIME/FRB bursts are left out because their positions are only known to arcminutes. Only the nearest 50 are listed, and `database_matches_truncated` says when there are more. SIMBAD is searched within at least 10 arcsec (`simbad_radius_arcsec`), and `simbad_host` names the host that answered. `simbad.type` is SIMBAD's own code and `simbad.type_description` its description. `iau_star` is the nearest star with an IAU name within the same radius, from a stored list and not from SIMBAD, so it also works when SIMBAD does not answer. That list covers 451 named stars, leaves out names approved after 2022-04-04, and gives J2000 positions without proper motion. An empty result therefore does not mean that nothing was ever detected there. An unknown `observatory_key`, or `custom` without coordinates, returns HTTP 422.

**Observatory visibility planning**  
`GET /api/alerts/{oid}/visibility` computes an hourly altitude curve, astronomical dark window (sun < −18°), peak altitude in darkness, moon separation, and observable flag (target > 30° for ≥1 hr in total during dark time) for any observer location. It covers one night: the one in progress at the site, otherwise the next, or the night starting on a given local date. The dark window and hours are sampled every 5 minutes. When the sun never reaches −18° there is no dark window and no peak altitude. Weather and telescope pointing limits are not considered; the ILMT, for example, only sees a narrow strip through its zenith. Built-in presets:

| Observatory | Location |
|-------------|----------|
| Devasthal (ARIES/ILMT) | Nainital, India |
| DRAO Penticton | British Columbia, Canada |
| DAO Victoria | British Columbia, Canada |
| Mauna Kea | Hawaii, USA |
| Paranal (VLT) | Atacama Desert, Chile |
| La Palma (ORM) | Canary Islands, Spain |
| Palomar | California, USA |

**REST API**  
All data accessible via JSON endpoints. Key routes:

```
GET /api/alerts/recent          Paginated alert list with filters
GET /api/alerts/{oid}           Full object detail + light curve + probabilities
GET /api/alerts/{oid}/visibility Observatory visibility computation
GET /api/alerts/conesearch/query PostGIS cone search (ra, dec, radius_arcsec)
GET /api/ilmt/followup          Follow-up planner (matches in Rubin Scout's own database, SIMBAD, GW events from the previous 30 days, observatory visibility; no verdict)
GET /api/observatories          Observatory preset list
GET /api/live-alerts/live/{id}  One live Fink alert (ZTF or Rubin)
GET /api/live-alerts/live/{id}/images/{kind}  Rubin's science, template or difference image (Rubin alerts only)
GET /api/live-alerts/live/{id}/sky      Star field around a Rubin alert
GET /api/live-alerts/live/{id}/history  Brightness history of a Rubin object, only the sightings that can be compared fairly
GET /api/gw/events              All GW events with candidate counts
GET /api/gw/stats               Ingested GW event counts by significance tier
POST /api/gw/events/{id}/crossmatch  GW-optical counterpart search (returns 422 until sky maps are ingested)
GET /api/gw/events/{id}/candidates   Read stored counterpart candidates
POST /api/ingest/chime/trigger  Manually trigger CHIME/FRB catalog ingestion (idempotent)
GET /api/health/ping            Keep-alive / uptime check
```

Full Swagger UI at `/api/docs` (development) and the live API docs link above.


# Running Tests

```bash
cd backend
pytest tests/ -v
```

## Run a specific test file

```bash
pytest tests/test_validation.py -v
```

## Run with coverage report

```bash
pytest tests/ --cov=app --cov-report=term-missing
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.11, FastAPI, SQLAlchemy (async), APScheduler |
| Database | PostgreSQL 17 + PostGIS (Supabase) |
| Frontend | React 18, Vite, Recharts, Tailwind CSS |
| Astronomy | astropy ≥ 6.1, astroquery, alerce client |
| Deployment | Vercel (frontend), Render (backend) |

---

## Quick Start

```bash
git clone https://github.com/Namrata-Modha/rubin-scout.git
cd rubin-scout
cp .env.example .env         # add TNS credentials and DATABASE_URL

# Backend
cd backend
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Dashboard at http://localhost:5173. API docs at http://localhost:8000/docs.

See [docs/getting-started.md](docs/getting-started.md) for environment variables and TNS credential setup.

---

## Project Structure

```
rubin-scout/
├── backend/app/
│   ├── api/             Route handlers (alerts, GW, images, subscriptions)
│   ├── ingestion/       TNS, ALeRCE, CHIME/FRB, Fink/ZTF ingestors + scheduler
│   ├── enrichment/      SIMBAD cross-matching, GW event ingestion, GW counterpart search (needs sky maps)
│   ├── utils/           Observatory presets
│   ├── models/          SQLAlchemy ORM
│   └── validation.py    Input validation, OID patterns, classification allowlist
├── frontend/src/
│   ├── components/      SkyMap, LightCurveChart, VisibilityCard, AlertTable
│   ├── pages/           Dashboard, AlertDetail, GravitationalWaves, FollowUpPlanner
│   └── lib/             API client, astronomy utilities, class metadata
├── backend/alembic/     Database migrations
├── docs/                Architecture notes, science guide
└── KEEPALIVE.md         Supabase free-tier keep-alive setup
```

---

## Contributing

Contributions are welcome — code, documentation, bug reports, and ideas alike.

- **How to contribute:** Fork the repo, create a branch off `main`, make focused commits with tests for backend logic, run `cd backend && ruff check app/` and `pytest tests/ -v`, then open a pull request against `main`. See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development workflow and areas where help is especially welcome.
- **How to report an issue:** Open a [GitHub issue](https://github.com/Namrata-Modha/rubin-scout/issues) with a clear description and steps to reproduce, labelled `bug`, `feature`, `documentation`, or `question`.
- **How to get support:** Ask a question by opening a GitHub issue with the `question` label, or start a discussion on the repository. For anything security-sensitive, see the Security section in [CONTRIBUTING.md](CONTRIBUTING.md) rather than filing a public issue.

All participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md).

**Privacy:** what the site and the chat assistant do with what you type is on the [privacy page](https://rubin-scout.vercel.app/privacy) of the site.

---

## Attribution

If you use Rubin Scout data in research, cite the upstream sources:

- ALeRCE: Förster et al. (2021), AJ, 161, 242
- Fink broker: Möller et al. (2021), MNRAS, 501, 3272
- ZTF: Bellm et al. (2019), PASP, 131, 018002
- GWTC events: per-event citations specified by the LVK collaboration at gwosc.org
- SIMBAD: Wenger et al. (2000), A&AS, 143, 9

## Credits

- **IAU star names:** [IAU Catalog of Star Names](https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt), IAU Division C Working Group on Star Names, version 2022-04-04, Creative Commons Attribution, converted to JSON (`backend/app/data/iau_star_names.json`).
- **SIMBAD:** object data and object type descriptions (`backend/app/data/simbad_object_types.json`) come from [SIMBAD](https://simbad.cds.unistra.fr), operated at CDS, Strasbourg, France: Wenger et al. 2000, A&AS 143, 9, https://doi.org/10.1051/aas:2000332
- **Rubin images and brightness history:** Vera C. Rubin Observatory alerts, served by the [Fink broker](https://lsst.fink-portal.org): Möller et al. (2021), MNRAS, 501, 3272.
- **Star field on the Rubin alert page:** Digitized Sky Survey, STScI/NASA, coloured by CDS and served by its hips2fits service.

Naming these sources does not mean that the IAU, CDS, STScI, NASA, Fink or the Rubin Observatory endorses Rubin Scout.

---

Unlike primary brokers, Rubin Scout is a downstream aggregator — it ingests classified alert streams from Fink/ZTF and catalog feeds from TNS and ALeRCE, rather than processing raw telescope data. Observatory visibility is shown alongside alert data. Rubin Scout does not manage targets or observations, so it does not replace a Target Observation Manager.

*Rubin Scout is an independent open-source project and is not affiliated with the Vera C. Rubin Observatory or the LSST project.*

---

## License

MIT. See [LICENSE](LICENSE).
