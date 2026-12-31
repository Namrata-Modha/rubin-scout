# Science Guide

How Rubin Scout processes astronomical data, what cross-matching it performs, and how to interpret the results. Written for astronomers evaluating the tool's scientific utility, and for curious non-experts who want to understand what's happening under the hood.

## About Rubin Scout and the Rubin Observatory

**What is Rubin Scout?** Rubin Scout is an open-source website for exploring things that change in the sky, such as supernovae, gravitational wave events and fast radio bursts. It gathers discoveries from several public sources into one searchable database, adds classifications and catalog matches, and explains them in plain language. It is meant for students, citizen scientists and researchers new to this field. It does not run its own telescope.

**What is the Vera C. Rubin Observatory?** The Vera C. Rubin Observatory is an astronomy facility on Cerro Pachón in Chile that surveys the southern-hemisphere sky. It has the 8.4-metre Simonyi Survey Telescope and the 3.2-gigapixel LSST Camera, and it carries out the Legacy Survey of Space and Time (LSST). It is named after Vera Rubin, an astronomer whose work gave the first convincing evidence for dark matter. Rubin Scout is a separate project and is not part of the observatory.

**What is LSST (the Legacy Survey of Space and Time)?** LSST is the ten-year sky survey carried out by the Vera C. Rubin Observatory in Chile. The observatory images the southern-hemisphere sky again and again, so that changes can be spotted by comparing new images with older ones. Each change it detects produces an alert. On Rubin Scout, "LSST alerts" and "Rubin alerts" mean the same thing.

**What is an astronomical alert, and what is a transient?** A transient is something in the sky that appears, brightens or fades over a limited time, such as an exploding star. An alert is an automatic notice that a survey sends when it sees something change at a position in the sky. An alert is not proof of what the object is: it may be a supernova, a variable object, or even an image artifact, until further observations settle it.

**What is Fink, and how do Rubin alerts reach this site?** Fink is an open, community-driven alert broker: a service that receives a survey's alerts, adds information such as classifier scores, and lets people pick out the ones they care about. Rubin sends its alerts to community brokers, and Fink is one of them. Rubin Scout asks Fink's LSST service for five curated selections of alerts every 15 minutes. It asks only about observations at least 45 minutes old, so a Rubin alert appears here 45 to 60 minutes after observation at the earliest. Alerts that reach Fink later are missed. Alerts only exist while Rubin is observing.

**Is Rubin Scout affiliated with the Rubin Observatory?** No. Rubin Scout is not affiliated with the Vera C. Rubin Observatory. It is an independent open-source project that uses publicly available data, including Rubin alerts passed on by the Fink broker.

**What data sources does Rubin Scout use?** The IAU Transient Name Server (reported discoveries), ALeRCE (machine-learning classifications and ZTF light curves), the Fink broker (ZTF alerts daily, and Rubin/LSST alerts every 15 minutes with a delay of at least 45 minutes), GWOSC (gravitational wave events), SIMBAD (catalog cross-matches), the Legacy Survey and Digitized Sky Survey (sky images) and CHIME/FRB (fast radio bursts).

**What can't the site do yet?** It cannot search for optical counterparts of gravitational wave events: no skymaps are ingested yet, so that search returns HTTP 422 for every event. It is not real-time; it checks its sources on a schedule, and Rubin alerts appear about 45 to 60 minutes after observation at the earliest. It does not classify objects itself, and Rubin alerts have no kilonova or superluminous-supernova tag. Catalog matches are by position only.

**How bright are supernovae, kilonovae and other transients?** Supernovae are extremely bright: one can briefly outshine its entire host galaxy before fading. Superluminous supernovae are brighter still. Kilonovae are much fainter than ordinary supernovae and fade within days. Novae are much fainter again. Quasars and other active galactic nuclei can appear far brighter than ordinary galaxies. How bright any of them looks from Earth also depends on its distance, so a powerful explosion can still look very faint.

**What is a magnitude?** Magnitude is the scale astronomers use for brightness, and it runs backwards: a lower number means a brighter object. Each step of one magnitude is a factor of about 2.5 in brightness. The faintest stars visible to the naked eye are about magnitude 6, so something at magnitude 20 needs a telescope. Rubin Scout shows magnitudes on its alert and object pages.

**How long do transients last?** It depends on the type. Kilonovae last days. Novae last days to weeks. Type Ia, Type II and Type Ib/c supernovae last weeks to months, and superluminous supernovae months. Tidal disruption events, where a black hole tears a star apart, last months to years. Active galactic nuclei, blazars and quasars keep varying unpredictably.

## What Rubin Scout Is (and Isn't)

Rubin Scout is a **downstream visualization and cross-matching tool**. It does not classify alerts, run photometric pipelines, or process raw telescope data. It consumes transient discoveries from the IAU Transient Name Server (TNS), enriches them with machine learning classifications from ALeRCE, cross-matches them with astronomical catalogs, and lists gravitational wave events. It does not yet match gravitational wave events to positions on the sky.

Think of it as the layer between "a telescope detected something" and "a human understands what it means and can decide what to observe next."

## Data Flow

1. **TNS (Primary Source):** The IAU Transient Name Server is the authoritative registry for transient astronomical discoveries. TNS publishes daily CSV files containing all newly reported transients with spectroscopic classifications, precise coordinates, discovery dates, and redshifts. Rubin Scout ingests these daily files.

2. **ALeRCE (ML Enrichment):** For objects without spectroscopic classifications, Rubin Scout queries ALeRCE for machine learning classifications. ALeRCE processes ZTF alerts (and will process Rubin/LSST alerts) using stamp-based and light-curve-based classifiers. The system stores the full probability vector from ALeRCE's light-curve classifier, not just the top prediction.

3. **Light Curve Retrieval:** The system fetches photometric time-series data from:
   - TNS API (for objects with reported photometry)
   - ALeRCE API (for ZTF light curves with quality scores)

4. **SIMBAD Cross-Matching:** Unenriched objects are cross-matched against SIMBAD within 5 arcseconds, newest first (up to 50 per 15-minute cycle), to identify known astronomical associations (known galaxies, AGN, variable stars, etc.).

5. **Storage:** All enriched data is stored in PostgreSQL with PostGIS spatial indexing for efficient sky-position queries.

6. **API and Dashboard:** The processed, enriched data is served through a REST API and interactive web dashboard with human-friendly translations.

## Classification Sources and Confidence

Rubin Scout displays two types of classifications:

**Spectroscopic (TNS):** When TNS reports a spectroscopic type (e.g., "SN Ia"), this is a human-verified classification from actual spectrum analysis. These have `classifier_name = "spectroscopic"`. TNS gives no classifier score: the stored `classification_probability` is a placeholder, 1.0 with a type and 0.5 without. The dashboard cards, the object page and the follow-up planner therefore show "classified" or "not yet classified" for TNS objects.

**Catalog listing (CHIME/FRB):** fast radio bursts have no classifier score either: the stored `classification_probability` of 1.0 is a placeholder. The site says "listed in CHIME/FRB Catalog 1" instead.

**Machine Learning (ALeRCE):** For objects without spectroscopic confirmation, ALeRCE provides probabilistic classifications from its light-curve classifier. The probability ranges from 0 to 1, and the full probability vector across all classes is stored and displayed.

For ALeRCE objects the dashboard cards show the score of the top class and the object page lists the stored class probabilities, allowing users to assess confidence and identify ambiguous cases.

**Which rows have a score:** only ALeRCE rows. In the API, `has_real_score` says so next to `classification_probability`, and cone search and gravitational wave candidate results give `probability: null` for all other rows. `min_probability` in `/api/alerts/recent`, and the dashboard's "Min ALeRCE score" slider, only filter ALeRCE rows; TNS and CHIME/FRB rows are never hidden by them. A TNS row that was later enriched from ALeRCE still counts as having no score: the ALeRCE score is for ALeRCE's class, not the TNS type, and the next TNS update overwrites it with the placeholder. Any ALeRCE probabilities stored for such an object are listed on its object page.

## Classification Taxonomy

Rubin Scout tracks the following transient classes:

| Class | Full Name | What It Is | Typical Timescale |
|-------|-----------|-----------|------------------|
| SNIa | Type Ia Supernova | White dwarf thermonuclear detonation | Weeks to months |
| SNII | Type II Supernova | Massive star core collapse (hydrogen-rich) | Weeks to months |
| SNIbc | Type Ib/c Supernova | Stripped-envelope core collapse | Weeks to months |
| SLSN | Superluminous Supernova | Extremely energetic explosion (10-100x normal SN) | Months |
| TDE | Tidal Disruption Event | Star torn apart by supermassive black hole | Months to years |
| KN | Kilonova | Neutron star merger (GW counterpart) | Days |
| AGN | Active Galactic Nucleus | Supermassive black hole accretion | Variable (stochastic) |
| Blazar | Blazar | AGN with jet pointed at Earth | Variable |
| QSO | Quasar | Luminous AGN at cosmological distance | Variable |
| CV/Nova | Nova | Thermonuclear flash on white dwarf surface | Days to weeks |

## Light Curve Quality: The Real/Bogus Score

Each ZTF detection includes an `rb` (Real/Bogus) score from 0 to 1, generated by a machine learning classifier that distinguishes real astrophysical sources from artifacts (cosmic rays, image processing glitches, satellite trails, etc.).

**Interpretation:**
- **rb > 0.55:** Likely real astronomical source
- **rb < 0.55:** Likely artifact or noise

This score is stored for all detections and can be used for quality filtering, though it's not currently exposed in the dashboard interface.

## Gravitational Wave Cross-Matching

**Not active yet.** No GW event in Rubin Scout carries a sky position, so no spatial matching between GW events and transients takes place. This section describes the search that will apply once skymaps are ingested. Fast radio bursts are not matched against GW events either, by time or by position.

**Follow-up planner:** the planner lists GW events from the 30 days before an observation. An event with no sky position is listed under "Not compared". The type shown for an event is inferred from its measured masses, not given by a classifier. The planner does not recommend whether to observe. Its list of objects comes only from Rubin Scout's own database, a limited selection of TNS and ALeRCE objects. ZTF is not queried, so an empty list does not mean that nothing was detected there.

**How it will work:** For a chosen GW event, the system queries the database for optical transients that fall within the event's credible sky region and a configurable time window.

**Spatial matching:** For well-localized events (GW170817, for example, had 28 deg² at 90% credibility), the system approximates the credible region as a circle with radius r = sqrt(area_90 / π) and uses PostGIS ST_DWithin for efficient spatial queries from the skymap centroid.

**Time window:** Searches from 7 days before the GW event (to catch pre-existing transients that might be coincident) to 30 days after (configurable up to 365 days). The time window accounts for both:
- Pre-cursors (some models predict optical emission before merger)
- Post-merger emission (kilonova, afterglow, late-time components)

**Limitations of the current approach:**
- **No skymaps ingested yet:** no GW event currently carries a sky position or credible area, so the "Search for optical counterparts" button is disabled and its API endpoint returns HTTP 422 for every event. The method described here applies once skymap ingestion lands (see `docs/gw-skymaps.md`).
- **Circular approximation:** Uses skymap centroid + circular radius rather than the full HEALPix probability map. This simplification works well for compact skymaps (GW170817) but is less accurate for large, irregular, or multi-modal distributions.
- **No luminosity distance filtering:** Does not incorporate the GW posterior on luminosity distance. A future version could filter candidates by comparing host galaxy redshift to the GW distance estimate.
- **Uniform probability assumption:** All candidates within the credible region are treated equally; the actual probability density within the region is not used for ranking.
- **No rate/luminosity priors:** Does not weight candidates by expected kilonova luminosity, supernova rates at the inferred distance, or other astrophysical priors.

**Planned improvements:**
- Full HEALPix skymap integration
- Luminosity distance filtering using host galaxy redshifts
- Bayesian ranking using source rate priors
- Integration with telescope scheduling systems

**Pre-loaded events:** Five notable GW events carry hand-written descriptions, keyed on the long-form names GWOSC actually serves: GW170817 (first BNS with EM counterpart AT2017gfo), GW190521 (most massive BBH), GW200105_162426 and GW200115_042309 (first NSBH detections), and GW231123_135430 (highest-mass BBH). Every other event's description is generated from its stored catalog parameters instead.

## Rubin/LSST Alerts

Rubin Observatory's alerts reach Rubin Scout through a separate Fink deployment (`lsst.fink-portal.org`). Unlike ZTF, LSST alerts carry no single classification label. Fink instead offers named "tags": curated selections of alerts. Rubin Scout pulls five of them every 15 minutes, asking only for alerts observed at least 45 minutes earlier. The descriptions below are Fink's own, as served by its `/api/v1/tags` endpoint:

| Tag | What it selects, in plain words |
|-----|-------------------------------|
| `most_likely_sn` | Alerts likely to be supernovae, according to Fink's SuperNNova and CATS classifiers |
| `sn_near_galaxy_candidate` | Alerts that match a galaxy in catalogs and have properties consistent with a supernova |
| `in_tns` | Alerts that already had a known counterpart in the Transient Name Server (listed either as an unclassified transient, an AT, or as confirmed) at the time Rubin emitted the alert |
| `extragalactic_new_candidate` | Alerts that are new (first appeared less than 5 days before the alert), brighter than magnitude 24, and potentially extragalactic, with a fading or rising rate that passes Fink's cuts |
| `extragalactic_lt20mag_candidate` | Alerts that are rising, brighter than magnitude 20, and extragalactic candidates |

**One tag per alert.** The tags overlap, but each alert is stored once. The tags are pulled in the order listed above, and an alert is kept under the first tag that returned it; the same alert found later under another tag is ignored. So an alert that is both a likely supernova and in TNS appears as `most_likely_sn`. The stored tag is the alert's "classification" on the platform. It is a selection label, not a spectroscopic or physical classification.

**No kilonova or SLSN.** LSST has no kilonova or superluminous-supernova tag or score, so those never appear for Rubin alerts.

**The three images.** Rubin finds changes by subtraction. It takes a new photo, subtracts an older photo of the same spot, and looks at what is left. The alert page shows all three, exactly as Rubin made them:
- **New photo:** the one that set off the alert.
- **Older photo:** what the spot looked like before. It is built from earlier Rubin images and is also called the template or reference image.
- **What is left:** the difference. A bright spot is light that was not in the older photo. A dark spot means the object is fainter now than it was then.

The squares are Rubin's real pixels, about 0.2 arcseconds each. Each image is brightened separately, so shapes can be compared but brightness cannot. The wide star field at the top is not from Rubin. It comes from the Digitized Sky Survey, a much older survey, so the alert itself is usually not visible in it.

**Why some sightings are left out.** Rubin's brightness numbers say how much brighter or fainter something is than in the older photo. Rubin sometimes replaces that older photo. A number measured against the old one and a number measured against its replacement cannot be compared, just as two heights cannot be compared when each was measured from a different floor. So for each filter the chart shows only the sightings that used the same older photo as the newest sighting. For sightings before about mid-November 2026, Fink did not record which photo was used, so they are left out too. The page says how many are missing.

**Fading, brightening or turning.** The page says "fading" or "brightening" only when every filter that can be judged agrees. It compares the first night with the last night. Then it checks every night in between for a peak (brighter than both ends) or a dip (fainter than both ends). A change counts only when it is more than 3 times its measurement error and more than 10%.

One odd night can be a measurement problem, so a turn has to be confirmed. It is confirmed when the same filter shows it on two or more nights, when one night shows it very strongly (more than 5 times the error and more than 25%), or when another filter shows the same kind of turn within 3 days. The 5 and the 25% are our own choice from a sample of real objects, not a published standard.
- **Brightened, then started to fade:** at least one filter has a confirmed peak, and all the others only brightened.
- **Fading after a peak:** at least one filter has a confirmed peak, and all the others only faded.
- **Up and down, no single direction:** any other mix with a confirmed turn.
- **Signs of a change, but not clear enough:** there is a possible turn that is not confirmed, and the first and last nights do not settle the direction.

A small unconfirmed bump in a filter that clearly faded overall does not change "fading", and the page does not mention the bump.

**What this can get wrong.** The errors Rubin reports may be too small, so a false turn is still possible. A turn smaller than the limits is missed, and so is a peak between nights when Rubin did not look. Nothing is known from before the first sighting that can be compared fairly. A filter that Rubin used for only a small part of the time counts as much as the others, so it can hide a direction that the others agree on. The page does not say what the object is.

**What the detail page shows.** Each section appears only when there is data for it:
- **Name and summary:** the TNS name if the alert had one, otherwise the name of the Fink selection, with one or two sentences and the constellation. The constellation is worked out on the server from the object's RA and Dec using the 88 official IAU constellation boundaries (via astropy), and a position extremely close to a border can fall in the neighbouring constellation.
- **Images:** the star field and Rubin's three images. They are fetched from CDS and Fink when the page is opened, so they can be missing when those services do not answer.
- **Brightness chart:** the sightings that can be compared fairly, in microjanskys, with a colour and a marker shape for each filter. Higher is brighter, and below zero is fainter than in the older photo.
- **What the software thinks:** only the classifiers Fink actually ran. These are the CATS confidence, SuperNNova supernova-versus-other and early Type Ia. A CATS score is hidden when CATS did not run, and its class number is never shown. The scores are not proof: only a spectrum can confirm a type.
- **To put it in scale:** how faint the extra light is next to the faintest star visible to the eye (taken as magnitude 6), and how far the change stands above the noise.
- **All the technical details**, closed until opened: position, observation time and filter band; an AB magnitude when the difference flux is positive, the difference flux in nanojanskys and the signal-to-noise ratio; Rubin's reliability score, with its version; every catalog that returned a value, such as SIMBAD type, TNS name and type, Gaia, Legacy Survey, VSX and host-galaxy fields; and a table of the sightings in the chart. A negative difference flux means the source is fainter than the reference image, so it has no magnitude. The Mangrove angular-distance field is hidden because its unit is unconfirmed.

Alerts only exist while Rubin is observing. After the July 2026 storm closure, alerts resumed on 2026-10-30 (see `lsst-ingestion-recovery.md`). Between then and late December 2026 many Rubin alerts were never stored, because they were requested before they had reached Fink. Those have not been recovered.

## SIMBAD Cross-Matching

For each ingested object, Rubin Scout queries SIMBAD within 5 arcseconds. This identifies whether the transient position coincides with a known astronomical object (galaxy, star, AGN, etc.).

**Which object is stored:** Rubin Scout asks SIMBAD for the object nearest to the transient inside the 5-arcsecond cone and stores it with its angular separation, computed from the two positions. Matches made before this was fixed stored a placeholder separation of 0.0 arcseconds; those rows have not been backfilled, so a 0.0 on an older match means "unknown", not "exactly coincident". If SIMBAD returns no usable position for a match, the separation is left empty rather than invented.

**Which SIMBAD:** queries go to `simbad.cds.unistra.fr` first and fall back to the mirror `simbad.harvard.edu` (configurable with `SIMBAD_SERVER`). As of 2026-11, the Render deployment cannot reach CDS, so it should use the Harvard mirror. Both serve the same catalog.

**Search radius in the planner:** the follow-up planner searches SIMBAD within at least 10 arcseconds, even if a smaller radius was entered, and shows the radius used.

**When SIMBAD does not answer:** the follow-up planner says "SIMBAD unavailable, not checked". That is different from "no match", which means SIMBAD was asked and has nothing at that position.

**What the match distance means:** 5 arcseconds is a generous radius for point-source matching at ZTF's ~2 arcsecond resolution. In crowded fields (galactic plane, dense clusters), spurious matches are possible; the nearest object is not necessarily the physical counterpart. The match distance is stored and displayed, allowing users to assess the quality of the association.

**Match interpretation:**
- **< 1 arcsecond:** Very likely physical association
- **1-3 arcseconds:** Probable association
- **3-5 arcseconds:** Possible association, verify visually
- **Host galaxy matches:** Many transients occur in known galaxies; a match to a galaxy catalog entry is expected for extragalactic transients

**Object type:** the SIMBAD type code is stored as given. If SIMBAD gives none, the type is left empty. The planner and the object page show SIMBAD's description with the code beside it, for example "Red Supergiant (s*r)". A code that is not in the stored copy of SIMBAD's type table is shown alone.

## IAU Star Names

The follow-up planner also shows the nearest star with an IAU-approved name, if one lies within the radius searched in SIMBAD, for example "Betelgeuse, 0.2 arcsec away". It is compared by position only.

- **It is not a SIMBAD result.** The names come from a list stored with Rubin Scout, so they also appear when SIMBAD does not answer. The SIMBAD card then still says "SIMBAD unavailable, not checked".
- **The list is limited.** It covers 451 named stars and leaves out names approved after 2022-04-04. When nothing is shown, the position can still hold a star, even a named one.
- **Positions are J2000, without proper motion.** A star that moves quickly across the sky is not found at the position where it is seen today. Barnard's Star moves about 10 arcseconds a year.

## Coordinate Systems

- All sky positions stored in **ICRS (J2000)**, the standard astronomical reference frame
- RA in degrees (0 to 360), Dec in degrees (-90 to +90)
- PostGIS geography column for proper great-circle distance calculations
- Cone search radius specified in arcseconds
- The constellation is worked out on the server from the object's RA and Dec using the 88 official IAU constellation boundaries (via astropy), and a position extremely close to a border can fall in the neighbouring constellation

## Time Conventions

- All timestamps stored as timezone-aware UTC
- Modified Julian Date (MJD) preserved alongside converted timestamps for compatibility with astronomical tools
- MJD-to-UTC conversion uses Astropy's Time class (MJD = days since November 17, 1858)
- Dashboard displays relative time ("3 days ago") for readability
- API accepts and returns ISO 8601 formatted timestamps

## The Cosmos Translation Layer

Rubin Scout's `cosmos.js` module maps every classification to:
- A human-readable name and one-line summary
- An emoji identifier for quick visual scanning
- A full paragraph explaining what the event type is and why it matters

The constellation shown for an object does not come from this module. It is worked out on the server from the object's RA and Dec using the 88 official IAU constellation boundaries (via astropy), and a position extremely close to a border can fall in the neighbouring constellation.

**This is not "dumbing down" the science.** It's making the same information accessible to multiple audiences:
- Professional astronomers can use the API for raw data
- Graduate students can use the dashboard for quick assessment
- Undergraduate students can explore without astronomical jargon barriers
- Curious non-experts can understand what telescopes are discovering

The raw data (RA/Dec, MJD, magnitude, classifier probabilities) is always available through the API and detail pages for those who need it.

## Limitations and Caveats

1. **Classification accuracy depends on upstream sources.** Rubin Scout does not reclassify. It trusts TNS spectroscopic classifications (which are human-verified) and displays ALeRCE ML classifications with full probability distributions. If ALeRCE misclassifies an object, that error propagates.

2. **SIMBAD matching is positional only.** A 5-arcsecond match means "there's a known object near this position," not necessarily a physical association. Users should verify plausible associations using the match distance and object types. Only the nearest object is stored, and older matches carry a placeholder 0.0 separation (see above).

3. **GW cross-matching is not active, and will be approximate.** It needs skymaps, which are not ingested yet. The circular skymap approximation and uniform probability assumption are simplifications of the real probability distribution. See the GW section above for detailed limitations.

4. **Light curves are stored as-is.** No host-galaxy subtraction, extinction correction, or photometric recalibration is applied. These are tasks for dedicated photometry pipelines, not downstream visualization tools.

5. **A position right on a constellation border can show the neighbouring constellation.** The constellation is worked out on the server from the object's RA and Dec using the 88 official IAU constellation boundaries (via astropy), and a position extremely close to a border can fall in the neighbouring constellation.

6. **Ingestion is polling-based (15-minute intervals).** The current system polls TNS daily and ALeRCE every 15 minutes via REST APIs. This is not real-time. The planned Kafka consumer will reduce latency to seconds for ALeRCE alerts.

7. **TNS coverage is authoritative but incomplete.** TNS contains only discoveries reported by observing teams. Not all transients discovered by ZTF or other surveys are reported to TNS. For comprehensive ZTF coverage, direct broker access (via ALeRCE Kafka streams or Pitt-Google Pub/Sub) would be required.

## Data Attribution

If you use Rubin Scout in published work, please cite:

- **TNS:** Transient Name Server (www.wis-tns.org)
- **ALeRCE:** Förster et al. (2021), AJ, 161, 242
- **ZTF:** Bellm et al. (2019), PASP, 131, 018002
- **LIGO/Virgo/KAGRA:** Per event as specified by the LVK collaboration (see GWOSC documentation)
- **SIMBAD:** Wenger et al. (2000), A&AS, 143, 9
- **Astropy:** Astropy Collaboration et al. (2022), ApJ, 935, 167

## Credits

- **IAU star names:** [IAU Catalog of Star Names](https://www.pas.rochester.edu/~emamajek/WGSN/IAU-CSN.txt), IAU Division C Working Group on Star Names, version 2022-04-04, Creative Commons Attribution, converted to JSON (`backend/app/data/iau_star_names.json`).
- **SIMBAD:** object data and object type descriptions (`backend/app/data/simbad_object_types.json`) come from [SIMBAD](https://simbad.cds.unistra.fr), operated at CDS, Strasbourg, France: Wenger et al. 2000, A&AS 143, 9, https://doi.org/10.1051/aas:2000332

Naming these sources does not mean that the IAU or CDS endorses Rubin Scout.

## Citing Rubin Scout

Rubin Scout itself is open-source software (MIT License) and can be cited via its GitHub repository: https://github.com/Namrata-Modha/rubin-scout

Once gravitational wave cross-matching is active, if you use it in published research, please acknowledge: "Gravitational wave counterpart search performed using Rubin Scout (github.com/Namrata-Modha/rubin-scout)."