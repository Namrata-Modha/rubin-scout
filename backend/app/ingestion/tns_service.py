"""
IAU Transient Name Server (TNS) Ingestion Service WITH PHOTOMETRY SUPPORT.
All credentials from environment variables. Nothing hardcoded.

FIXED VERSION: Matches your actual Detection model fields
"""

import csv
import io
import json
import logging
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
from astropy.time import Time
from sqlalchemy import and_, case, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.ingestion.detections import insert_detections
from app.models.models import Detection, IngestionLog, Object

logger = logging.getLogger(__name__)
settings = get_settings()

TNS_BASE_URL = "https://www.wis-tns.org"
TNS_API_URL = f"{TNS_BASE_URL}/api"
TNS_CSV_BASE = f"{TNS_BASE_URL}/system/files/tns_public_objects"

TNS_TYPE_MAP = {
    "SN Ia": "SNIa", "SN Ia-91T-like": "SNIa", "SN Ia-91bg-like": "SNIa",
    "SN Ia-CSM": "SNIa", "SN Ia-pec": "SNIa", "SN Ia-SC": "SNIa",
    "SN II": "SNII", "SN IIP": "SNII", "SN IIL": "SNII",
    "SN IIn": "SNII", "SN IIn-pec": "SNII", "SN II-pec": "SNII",
    "SN Ib": "SNIbc", "SN Ic": "SNIbc", "SN Ic-BL": "SNIbc",
    "SN Ib/c": "SNIbc", "SN Ib-pec": "SNIbc", "SN Ic-pec": "SNIbc", "SN I": "SNIbc",
    "SLSN-I": "SLSN", "SLSN-II": "SLSN", "SLSN-R": "SLSN",
    "TDE": "TDE", "AGN": "AGN", "Nova": "CV/Nova", "CV": "Nova",
    "Kilonova": "KN", "LBV": "CV/Nova",
}

TNS_SOURCE_NAME = "tns_csv"

# TNS sometimes publishes no file for a day. Whether it adds one later is not
# known, so the scheduler keeps asking for this many days, counting yesterday.
LOOKBACK_DAYS = 7

# The least time between two requests for the same older date.
OLDER_DATE_RETRY = timedelta(hours=6)

# IngestionLog status recorded once for a date that left the lookback window
# without a completed file. It is also what stops the warning being repeated.
STATUS_GAVE_UP = "gave_up"

# Columns a daily file must have to be read at all.
REQUIRED_CSV_COLUMNS = {"name", "ra", "declination", "type"}


class TNSFileError(ValueError):
    """The downloaded file is not a TNS daily file we can read."""


# TNS filter name to our band mapping
TNS_FILTER_MAP = {
    "g-ZTF": "g", "r-ZTF": "r", "i-ZTF": "i",
    "G-Gaia": "G", "orange-ATLAS": "o", "cyan-ATLAS": "c",
    "w-PS1": "w", "g-PS1": "g", "r-PS1": "r", "i-PS1": "i", "z-PS1": "z",
    "Clear": "clear", "V": "V", "R": "R", "I": "I", "B": "B",
}


def _map_tns_type(tns_type):
    if not tns_type or tns_type.strip() == "":
        return None
    return TNS_TYPE_MAP.get(tns_type.strip())


def _parse_tns_ra(ra_str):
    if not ra_str or ra_str.strip() == "":
        return None
    try:
        return float(ra_str)
    except ValueError:
        pass
    try:
        parts = ra_str.strip().split(":")
        if len(parts) == 3:
            h, m, s = float(parts[0]), float(parts[1]), float(parts[2])
            return (h + m / 60 + s / 3600) * 15
    except (ValueError, IndexError):
        pass
    return None


def _parse_tns_dec(dec_str):
    if not dec_str or dec_str.strip() == "":
        return None
    try:
        return float(dec_str)
    except ValueError:
        pass
    try:
        dec_str = dec_str.strip()
        sign = -1 if dec_str.startswith("-") else 1
        dec_str = dec_str.lstrip("+-")
        parts = dec_str.split(":")
        if len(parts) == 3:
            d, m, s = float(parts[0]), float(parts[1]), float(parts[2])
            return sign * (d + m / 60 + s / 3600)
    except (ValueError, IndexError):
        pass
    return None


def _parse_tns_date(date_str):
    """Parse TNS date string to datetime."""
    if not date_str or date_str.strip() == "":
        return None
    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"]:
        try:
            return datetime.strptime(date_str.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _datetime_to_mjd(dt):
    """Convert datetime to Modified Julian Date."""
    if not dt:
        return None
    return Time(dt).mjd


def _clean(val):
    """Strip whitespace and surrounding quotes from CSV values."""
    if val is None:
        return ""
    return val.strip().strip('"')


class TNSIngestionService:
    def __init__(self):
        self.api_key = settings.tns_api_key
        self.bot_id = settings.tns_bot_id
        self.bot_name = settings.tns_bot_name
        # Outcome of the latest ingest_from_daily_csv call, which returns only a count.
        self.last_status = None

    def _get_headers(self):
        if settings.has_tns_bot:
            ua = f'tns_marker{{"tns_id": {settings.tns_bot_id}, "type": "bot", "name": "{settings.tns_bot_name}"}}'
        elif settings.has_tns_user:
            ua = f'tns_marker{{"tns_id": {settings.tns_user_id}, "type": "user", "name": "{settings.tns_user_name}"}}'
        else:
            logger.warning("No TNS credentials. Set TNS_USER_ID + TNS_USER_NAME in .env")
            return {}
        return {"User-Agent": ua}

    async def ingest_needed_days(self, session):
        """The scheduled TNS step: fetch only the daily files still missing.

        Yesterday's file is requested on every run until one completes, then not
        again. At most one older date without a completed run is tried per run,
        and each older date at most once every OLDER_DATE_RETRY. All of this is
        read from ingestion_log, so a restart changes nothing.
        """
        if not self._get_headers():
            return 0

        today = datetime.now(timezone.utc).date()
        history = await self._attempts_by_date(session, today)
        await self._report_dates_given_up(session, today, history)

        count = 0
        yesterday = today - timedelta(days=1)
        if not history.get(yesterday, {}).get("completed"):
            count += await self.ingest_from_daily_csv(session, yesterday)
            if self.last_status not in ("completed", "no_data"):
                # TNS is not answering properly. Asking it for a second file now
                # could only make the shared cycle wait longer.
                return count

        older = self._older_date_due(today, history)
        if older is not None:
            logger.info(f"Checking again for the missing TNS file of {older}")
            count += await self.ingest_from_daily_csv(session, older)
        return count

    async def _attempts_by_date(self, session, today):
        """What ingestion_log says about each recent file date.

        Reaches back twice LOOKBACK_DAYS, so that a date which left the window
        while the service was down is still reported.
        """
        file_date = IngestionLog.query_params["date"].astext
        oldest = today - timedelta(days=2 * LOOKBACK_DAYS)
        rows = await session.execute(
            select(
                file_date,
                func.max(IngestionLog.started_at),
                func.bool_or(IngestionLog.status == "completed"),
                func.bool_or(IngestionLog.status == STATUS_GAVE_UP),
            )
            .where(
                IngestionLog.source == TNS_SOURCE_NAME,
                file_date >= oldest.strftime("%Y%m%d"),
            )
            .group_by(file_date)
        )
        return {
            datetime.strptime(day, "%Y%m%d").date(): {
                "last_attempt": last, "completed": completed, "gave_up": gave_up,
            }
            for day, last, completed, gave_up in rows
        }

    def _older_date_due(self, today, history):
        """The oldest date in the window that is missing and may be asked for now."""
        now = datetime.now(timezone.utc)
        for days_ago in range(LOOKBACK_DAYS, 1, -1):
            day = today - timedelta(days=days_ago)
            seen = history.get(day)
            if seen is None:
                return day
            if not seen["completed"] and now - seen["last_attempt"] >= OLDER_DATE_RETRY:
                return day
        return None

    async def _report_dates_given_up(self, session, today, history):
        """Warn once about each date that left the window without a file."""
        for days_ago in range(2 * LOOKBACK_DAYS, LOOKBACK_DAYS, -1):
            day = today - timedelta(days=days_ago)
            seen = history.get(day)
            # A date with no row at all was never asked for: a new database, or
            # the service was down. There is nothing true to say about its file.
            if seen is None or seen["completed"] or seen["gave_up"]:
                continue
            message = (
                f"No TNS file for {day} was stored within {LOOKBACK_DAYS} days. It will "
                "not be requested again automatically; POST /api/ingest/tns/seed can "
                "still fetch it."
            )
            logger.warning(message)
            now = datetime.now(timezone.utc)
            session.add(IngestionLog(
                source=TNS_SOURCE_NAME,
                query_params={"date": day.strftime("%Y%m%d")},
                status=STATUS_GAVE_UP,
                error_message=message,
                objects_ingested=0,
                started_at=now,
                completed_at=now,
            ))
        await session.commit()

    async def ingest_from_daily_csv(self, session, date=None):
        """Download and store one daily file, whatever ingestion_log says.

        Yesterday's file, the default, replaces what is stored. An older file may
        hold less than we already know, so it only adds missing objects and fills
        empty fields.
        """
        self.last_status = None
        headers = self._get_headers()
        if not headers:
            return 0

        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date()
        if date is None:
            date = yesterday
        elif isinstance(date, datetime):
            date = date.date()
        fill_only = date < yesterday

        date_str = date.strftime("%Y%m%d")
        csv_url = f"{TNS_CSV_BASE}/tns_public_objects_{date_str}.csv.zip"
        logger.info(f"Downloading TNS daily CSV for {date_str}")

        log_entry = IngestionLog(
            source=TNS_SOURCE_NAME,
            query_params={"date": date_str, "url": csv_url},
            started_at=datetime.now(timezone.utc),
        )
        session.add(log_entry)
        # Committed, not only flushed: the attempt must be on record even if the
        # process dies here, or a restart would ask for the same file at once.
        await session.commit()
        log_id = log_entry.id

        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
                response = await client.get(csv_url, headers=headers)

                if response.status_code == 404:
                    logger.warning(f"TNS CSV not found for {date_str}")
                    log_entry.status = "no_data"
                    log_entry.completed_at = datetime.now(timezone.utc)
                    await session.commit()
                    self.last_status = "no_data"
                    return 0

                if response.status_code == 401:
                    logger.error("TNS 401 — credentials rejected. Check TNS_API_KEY in Render env vars.")
                elif response.status_code == 403:
                    logger.warning(
                        "TNS returned 403 — likely transient (rate-limit or upstream hiccup), "
                        "will retry next cycle. If this persists across many cycles, check "
                        "TNS_API_KEY in Render env vars."
                    )
                if response.status_code in (401, 403):
                    log_entry.status = "auth_failed"
                    log_entry.error_message = f"HTTP {response.status_code}"
                    log_entry.completed_at = datetime.now(timezone.utc)
                    await session.commit()
                    self.last_status = "auth_failed"
                    return 0

                response.raise_for_status()

            count = await self._process_csv_zip(session, response.content, fill_only)
            log_entry.objects_ingested = count
            log_entry.status = "completed"
            log_entry.completed_at = datetime.now(timezone.utc)
            await session.commit()
            self.last_status = "completed"
            logger.info(f"TNS CSV ingestion: {count} objects from {date_str}")
            return count

        except Exception as e:
            self.last_status = "failed"
            # Roll back first. After a database error every further statement
            # would fail too, including the one that records the failure.
            await session.rollback()
            await session.execute(
                update(IngestionLog).where(IngestionLog.id == log_id).values(
                    status="failed",
                    error_message=(str(e) or type(e).__name__)[:500],
                    objects_ingested=0,
                    completed_at=datetime.now(timezone.utc),
                )
            )
            await session.commit()
            # Log the exception TYPE alongside the message: every httpx
            # timeout and connection error stringifies to the empty string,
            # so this line used to read "TNS CSV ingestion failed: " and say
            # nothing about what went wrong. Same fix as fink_service.
            logger.error(
                "TNS CSV ingestion failed: %s: %s",
                type(e).__name__, str(e) or "(no message)", exc_info=True,
            )
            return 0

    async def _process_csv_zip(self, session, zip_bytes, fill_only=False):
        """
        Parse TNS CSV zip. TNS CSV format:
          Line 1: date range (e.g. "2026-04-05 00:00:00 - 23:59:59")
          Line 2: column headers ("objid","name_prefix","name","ra",...)
          Line 3+: data rows

        We scan for the header line containing "objid" and skip everything before it.
        A file with no usable header raises TNSFileError, so the run is recorded as
        failed and the date is asked for again.
        """
        count = 0
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = [name for name in zf.namelist() if name.endswith(".csv")]
            if not names:
                raise TNSFileError("The TNS zip contains no CSV file")
            for name in names:
                raw = zf.read(name).decode("utf-8", errors="replace")
                lines = raw.splitlines(keepends=True)

                # Find the header line
                header_idx = None
                for i, line in enumerate(lines):
                    if "objid" in line.lower():
                        header_idx = i
                        break

                if header_idx is None:
                    first = lines[0].strip()[:200] if lines else "(empty file)"
                    raise TNSFileError(
                        f"No header row with 'objid' found in {name}. First line: {first}"
                    )

                # Reconstruct CSV from header line onward
                csv_text = "".join(lines[header_idx:])
                reader = csv.DictReader(io.StringIO(csv_text))

                logger.info(f"CSV columns: {reader.fieldnames}")
                missing = REQUIRED_CSV_COLUMNS - set(reader.fieldnames or [])
                if missing:
                    raise TNSFileError(f"{name} has no column {', '.join(sorted(missing))}")

                for row in reader:
                    ingested = await self._upsert_tns_object(session, row, fill_only)
                    if ingested:
                        count += 1
                    if count % 50 == 0 and count > 0:
                        await session.flush()

        await session.flush()
        return count

    async def _upsert_tns_object(self, session, row, fill_only=False):
        """Store one CSV row. With fill_only, never replace a stored value."""
        prefix = _clean(row.get("name_prefix"))
        name = _clean(row.get("name"))
        if not name:
            return False

        tns_name = f"{prefix}{name}" if prefix else name
        oid = tns_name

        ra = _parse_tns_ra(_clean(row.get("ra")))
        dec = _parse_tns_dec(_clean(row.get("declination")))
        if ra is None or dec is None:
            return False

        tns_type = _clean(row.get("type"))
        classification = _map_tns_type(tns_type)
        discovery_date = _parse_tns_date(_clean(row.get("discoverydate")))

        redshift = None
        try:
            z_str = _clean(row.get("redshift"))
            if z_str:
                redshift = float(z_str)
        except ValueError:
            pass

        confidence = 1.0 if classification else 0.5

        stmt = pg_insert(Object).values(
            oid=oid, ra=ra, dec=dec,
            first_detection=discovery_date, last_detection=discovery_date,
            n_detections=1, classification=classification,
            classification_probability=confidence,
            sub_classification=tns_type if tns_type else None,
            classifier_name="spectroscopic" if classification else None,
            broker_source="tns",
            alert_url=f"https://www.wis-tns.org/object/{name}",
            host_galaxy_redshift=redshift,
        )
        if fill_only:
            stmt = stmt.on_conflict_do_update(
                index_elements=["oid"], **self._fill_empty_fields(stmt.excluded)
            )
        else:
            stmt = stmt.on_conflict_do_update(
                index_elements=["oid"],
                set_={
                    "classification": classification or Object.classification,
                    # Belongs to the classification, so it only changes with it.
                    "classification_probability": (
                        confidence if classification else Object.classification_probability
                    ),
                    "sub_classification": tns_type if tns_type else Object.sub_classification,
                    "classifier_name": "spectroscopic" if classification else Object.classifier_name,
                    "host_galaxy_redshift": redshift if redshift else Object.host_galaxy_redshift,
                    "updated_at": datetime.now(timezone.utc),
                },
            )
        await session.execute(stmt)

        await session.execute(
            text(
                "UPDATE objects SET position = ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography "
                "WHERE oid = :oid AND position IS NULL"
            ),
            {"ra": ra, "dec": dec, "oid": oid},
        )
        return True

    @staticmethod
    def _fill_empty_fields(new):
        """ON CONFLICT arguments that only fill what the stored row lacks.

        The type, its confidence and the classifier name describe one
        classification, so they are filled together or not at all. A row that
        gains nothing is not touched, so its updated_at does not move.
        """
        untyped = and_(Object.classification.is_(None), Object.sub_classification.is_(None))
        fill_type = and_(untyped, new.sub_classification.is_not(None))
        fill_redshift = and_(
            Object.host_galaxy_redshift.is_(None), new.host_galaxy_redshift.is_not(None)
        )

        def typed(name):
            return case((fill_type, new[name]), else_=getattr(Object, name))

        return {
            "set_": {
                **{name: typed(name) for name in (
                    "classification", "classification_probability",
                    "sub_classification", "classifier_name",
                )},
                "host_galaxy_redshift": func.coalesce(
                    Object.host_galaxy_redshift, new.host_galaxy_redshift
                ),
                "updated_at": datetime.now(timezone.utc),
            },
            "where": or_(fill_type, fill_redshift),
        }

    async def search_recent(self, session, days_back=7, classified_only=False):
        if not settings.has_tns_bot:
            logger.warning("TNS API search requires bot credentials in .env")
            return 0
        total = 0
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                form_data = {
                    "api_key": settings.tns_api_key,
                    "data": json.dumps({
                        "discovered_period_value": str(days_back),
                        "discovered_period_units": "days",
                        "unclassified_at": 0 if classified_only else 1,
                        "classified_sne": 1, "num_page": 50, "page": 0,
                    }),
                }
                response = await client.post(f"{TNS_API_URL}/get/search", data=form_data, headers=self._get_headers())
                response.raise_for_status()
                result = response.json()
            for obj in result.get("data", {}).get("reply", []):
                objname = obj.get("objname", "")
                if not objname:
                    continue
                detail = await self._get_object_detail(objname)
                if detail:
                    prefix = obj.get("prefix", "AT")
                    if await self._upsert_from_api(session, detail, prefix):
                        total += 1
                        # CRITICAL: Now fetch photometry for this object
                        await self._fetch_and_store_photometry(session, objname, f"{prefix}{objname}")
            await session.commit()
        except Exception as e:
            logger.error(f"TNS API search failed: {e}", exc_info=True)
        return total

    async def _get_object_detail(self, objname):
        """
        Get object details from TNS API.
        NOTE: photometry="1" to get light curve data!
        """
        if not settings.has_tns_bot:
            return None
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    f"{TNS_API_URL}/get/object",
                    data={
                        "api_key": settings.tns_api_key,
                        "data": json.dumps({
                            "objname": objname,
                            "objid": "",
                            "photometry": "1",  # CHANGED FROM "0" TO "1"
                            "spectra": "0"
                        })
                    },
                    headers=self._get_headers(),
                )
                response.raise_for_status()
                return response.json().get("data", {}).get("reply", {})
        except Exception as e:
            logger.warning(f"TNS detail fetch failed for {objname}: {e}")
            return None

    async def _fetch_and_store_photometry(self, session, objname, oid):
        """
        Fetch photometry for an object and store it in detections table.

        Args:
            session: Database session
            objname: TNS object name (without prefix, e.g. "2026huy")
            oid: Full object ID in our database (e.g. "SN2026huy")
        """
        detail = await self._get_object_detail(objname)
        if not detail:
            logger.warning(f"Could not fetch photometry for {objname}")
            return 0

        photometry = detail.get("photometry", [])
        if not photometry:
            logger.info(f"No photometry data available for {objname}")
            return 0

        # Check existing detections to avoid duplicates
        # Use detection_time instead of obs_date
        existing = await session.execute(
            select(Detection.detection_time).where(Detection.oid == oid)
        )
        existing_times = {row[0] for row in existing.fetchall()}

        rows = []
        for phot in photometry:
            obs_date_str = phot.get("obsdate", "")
            obs_date = _parse_tns_date(obs_date_str)
            if not obs_date or obs_date in existing_times:
                continue

            # TNS photometry fields
            mag = phot.get("magnitude")
            mag_err = phot.get("e_magnitude")
            filter_value = phot.get("filters")
            filter_name = filter_value.get("name", "") if isinstance(filter_value, dict) else ""
            band = TNS_FILTER_MAP.get(filter_name, filter_name) if filter_name else None

            # Convert magnitude to float
            magnitude = None
            magnitude_err = None
            if mag:
                try:
                    magnitude = float(mag)
                    if mag_err:
                        magnitude_err = float(mag_err)
                except (ValueError, TypeError):
                    pass

            # Skip if we don't have magnitude data
            if magnitude is None:
                continue

            # Convert to MJD
            mjd = _datetime_to_mjd(obs_date)
            if mjd is None:
                continue

            rows.append({
                "oid": oid,
                "mjd": mjd,
                "detection_time": obs_date,
                "band": band,
                "magpsf": magnitude,
                "sigmapsf": magnitude_err,
                # ra and dec are optional - TNS photometry might not include them
                # candid, fid, isdiffpos, rb are ZTF-specific, leave as NULL for TNS
            })

        # TNS can list the same moment and band twice; only the first is kept.
        count = await insert_detections(session, rows)
        if count < len(rows):
            logger.info(
                f"Skipped {len(rows) - count} repeated photometry points for {objname}"
            )
        if count > 0:
            logger.info(f"Stored {count} photometry points for {objname}")

        return count

    async def _upsert_from_api(self, session, detail, prefix):
        objname = detail.get("objname", "")
        if not objname:
            return False
        oid = f"{prefix}{objname}"
        ra = _parse_tns_ra(str(detail.get("ra", "")))
        dec = _parse_tns_dec(str(detail.get("dec", "")))
        if ra is None or dec is None:
            return False
        tns_type = detail.get("type", "")
        classification = _map_tns_type(tns_type)
        discovery_date = _parse_tns_date(detail.get("discoverydate", ""))
        redshift = None
        try:
            z = detail.get("redshift")
            if z:
                redshift = float(z)
        except (ValueError, TypeError):
            pass
        confidence = 1.0 if classification else 0.5
        stmt = pg_insert(Object).values(
            oid=oid, ra=ra, dec=dec, first_detection=discovery_date, last_detection=discovery_date,
            n_detections=1, classification=classification, classification_probability=confidence,
            sub_classification=tns_type if tns_type else None,
            classifier_name="spectroscopic" if classification else None, broker_source="tns",
            alert_url=f"https://www.wis-tns.org/object/{objname}",
            host_galaxy_name=detail.get("hostname") or None, host_galaxy_redshift=redshift,
        ).on_conflict_do_update(
            index_elements=["oid"],
            set_={"classification": classification or Object.classification,
                   "classification_probability": (
                       confidence if classification else Object.classification_probability
                   ),
                   "sub_classification": tns_type if tns_type else Object.sub_classification,
                   "updated_at": datetime.now(timezone.utc)},
        )
        await session.execute(stmt)
        await session.execute(text(
            "UPDATE objects SET position = ST_SetSRID(ST_MakePoint(:ra, :dec), 4326)::geography WHERE oid = :oid AND position IS NULL"
        ), {"ra": ra, "dec": dec, "oid": oid})
        return True

    async def seed_recent_days(self, session, days=7):
        """
        Seed objects from TNS CSV, then fetch photometry for each via API.

        Downloads every day in the range, whatever ingestion_log says about it.
        """
        if not self._get_headers():
            logger.error("Cannot seed TNS: set TNS_USER_ID + TNS_USER_NAME in .env")
            return 0

        total = 0
        today = datetime.now(timezone.utc)

        # Step 1: Seed objects from CSV
        for d in range(1, days + 1):
            date = today - timedelta(days=d)
            count = await self.ingest_from_daily_csv(session, date)
            total += count
            logger.info(f"Day {date.strftime('%Y-%m-%d')}: {count} objects")

        # Step 2: Fetch photometry for all objects that don't have it
        if settings.has_tns_bot:
            logger.info("Fetching photometry for TNS objects...")
            phot_count = await self.backfill_photometry(session)
            logger.info(f"Fetched photometry for {phot_count} objects")
        else:
            logger.warning("No bot credentials - skipping photometry fetch. Set TNS_BOT_ID, TNS_BOT_NAME, TNS_API_KEY")

        logger.info(f"TNS seed complete: {total} objects from last {days} days")
        return total

    async def backfill_photometry(self, session, limit=None):
        """
        Backfill photometry for existing TNS objects that have no detections.

        Args:
            session: Database session
            limit: Maximum number of objects to process (None for all)

        Returns:
            Number of objects for which photometry was fetched
        """
        if not settings.has_tns_bot:
            logger.error("Backfill requires bot credentials. Set TNS_BOT_ID, TNS_BOT_NAME, TNS_API_KEY")
            return 0

        # Find all TNS objects with no detections
        query = text("""
            SELECT o.oid, o.alert_url
            FROM objects o
            LEFT JOIN detections d ON o.oid = d.oid
            WHERE o.broker_source = 'tns'
            AND d.oid IS NULL
        """)

        if limit:
            query = text(f"{str(query).rstrip()} LIMIT :limit")
            result = await session.execute(query, {"limit": limit})
        else:
            result = await session.execute(query)

        objects = result.fetchall()
        logger.info(f"Found {len(objects)} TNS objects without photometry")

        count = 0
        for oid, alert_url in objects:
            # Extract objname from alert URL
            # URL format: https://www.wis-tns.org/object/2026huy
            objname = alert_url.split("/")[-1] if alert_url else None
            if not objname:
                # Try to extract from oid (e.g., "SN2026huy" -> "2026huy")
                objname = oid.replace("SN", "").replace("AT", "")

            logger.info(f"Fetching photometry for {oid} (objname: {objname})")
            phot_count = await self._fetch_and_store_photometry(session, objname, oid)
            if phot_count > 0:
                count += 1
                logger.info(f"✓ {oid}: {phot_count} detections")
            else:
                logger.info(f"✗ {oid}: No photometry available")

            # Commit every 10 objects to avoid huge transactions
            if count % 10 == 0 and count > 0:
                await session.commit()

        await session.commit()
        logger.info(f"Backfill complete: fetched photometry for {count}/{len(objects)} objects")
        return count
