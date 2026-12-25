"""
Cross-matching service for enriching alerts with catalog data.

Queries SIMBAD (known astronomical objects) and TNS (Transient Name Server)
to add context to each alert: is this a known source? Is it near a galaxy?
Has it already been reported by another group?
"""

import asyncio
import json
import logging
import ssl
import time
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable, NamedTuple, Optional

import astropy.units as u
import httpx
from astropy.coordinates import SkyCoord
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.models import Object

logger = logging.getLogger(__name__)

# Politeness delay between successive SIMBAD cone searches. SIMBAD asks clients
# not to hammer the service; one query per second is well within their limits
# while keeping a 50-object batch bounded (~50s of wall clock, none of it
# blocking the event loop).
SIMBAD_RATE_LIMIT_SECONDS = 1.0

# Hard ceiling for one SIMBAD call of the batch step.
SIMBAD_CALL_TIMEOUT_SECONDS = 15.0
# Ceiling for one planner lookup across all hosts together: someone is waiting.
SIMBAD_LOOKUP_BUDGET_SECONDS = 18.0
# Whole-step budget: the step ends cleanly when it is spent, and the objects
# not reached are simply picked up by the next cycle.
SIMBAD_STEP_BUDGET_SECONDS = 300.0
# When SIMBAD is down, stop after this many failures in a row.
SIMBAD_MAX_CONSECUTIVE_TIMEOUTS = 3
# After that stop, the step is not run again for this long.
SIMBAD_PAUSE_SECONDS = 3600.0
# An object whose lookup failed because no host was available is left out of
# the batch for this long, so the same objects cannot hold the front of the
# queue forever. In memory only, capped, oldest dropped first.
SIMBAD_FAILED_SKIP_SECONDS = 6 * 3600.0
SIMBAD_FAILED_MAX_ENTRIES = 5000
# An object SIMBAD answered "no match" for is left out of the scheduler's batch
# for this long, so objects behind it get asked. A separate record from the
# failed one, also in memory only, capped, oldest dropped first.
SIMBAD_NO_MATCH_SKIP_SECONDS = 24 * 3600.0
SIMBAD_NO_MATCH_MAX_ENTRIES = 5000
# An object for which a host returned unreadable rows, and which did not end up
# matched, is left out of the scheduler's batch for this long. Otherwise such
# objects become adjacent once their neighbours are skipped and trip the
# consecutive-failure stop. In memory only, capped, oldest dropped first.
SIMBAD_UNREADABLE_SKIP_SECONDS = 6 * 3600.0
SIMBAD_UNREADABLE_MAX_ENTRIES = 5000

# Per connection and per read. The ceilings above bound the call as a whole.
SIMBAD_CONNECT_TIMEOUT_SECONDS = 5.0
SIMBAD_READ_TIMEOUT_SECONDS = 10.0

# The only SIMBAD hosts this app calls, in default order.
SIMBAD_HOSTS = ("simbad.cds.unistra.fr", "simbad.harvard.edu")
SIMBAD_TAP_URL = "https://{host}/simbad/sim-tap/sync"

# The whole lookup in one request. astroquery is not used here: before its first
# query it fetches the service's capabilities and column lists, and when those
# requests timed out the object type was silently missing from every later match.
_CONE_QUERY = (
    "SELECT TOP 1 main_id, ra, dec, otype, "
    "DISTANCE(POINT('ICRS', ra, dec), POINT('ICRS', {ra:.8f}, {dec:.8f})) AS dist "
    "FROM basic "
    "WHERE CONTAINS(POINT('ICRS', ra, dec), "
    "CIRCLE('ICRS', {ra:.8f}, {dec:.8f}, {radius:.8f})) = 1 "
    "ORDER BY dist"
)


class SimbadUnavailable(Exception):
    """A SIMBAD host could not be reached or did not answer in time.

    Distinct from "no object at this position", which is a normal answer.
    """


class SimbadUnreadable(SimbadUnavailable):
    """SIMBAD returned rows, but they could not be turned into a match.

    Still a failed call for host fallback and the consecutive-failure stop, but
    SIMBAD did answer, so the object is not recorded as failed.
    """


class SimbadAnswer(NamedTuple):
    """What a SIMBAD host said about a position. match is None for "no match"."""

    match: Optional[dict]
    host: str


class _LookupFailure(NamedTuple):
    host: str
    error: str
    answered: bool
    # Set when the failure is not upstream trouble; raises the cycle to ERROR.
    unexpected: Optional[BaseException] = None


# What SIMBAD or the network can do to us on a bad day. Any other exception
# class is more likely a bug on our side.
_EXPECTED_UPSTREAM_ERRORS = (
    httpx.HTTPError,  # timeouts, connection errors and error statuses
    json.JSONDecodeError,  # an error page instead of an answer
    OSError,  # includes TimeoutError and ConnectionError
)


def _unexpected_cause(exc: SimbadUnavailable) -> Optional[BaseException]:
    """The exception behind ``exc`` if it is not expected upstream trouble."""
    cause = exc.__cause__
    if cause is None or isinstance(cause, _EXPECTED_UPSTREAM_ERRORS):
        return None
    return cause


def _error_class(exc: BaseException) -> str:
    """A short label for a failed lookup, for the per-cycle summary."""
    root = exc.__cause__ if isinstance(exc, SimbadUnavailable) and exc.__cause__ else exc
    if isinstance(root, httpx.HTTPStatusError):
        return f"HTTP {root.response.status_code}"
    return type(root).__name__


@lru_cache(maxsize=1)
def _ssl_context() -> ssl.SSLContext:
    """Loading the certificates is slow, so it is done once."""
    return httpx.create_ssl_context()


class EnrichmentService:
    """Enriches alert objects with cross-catalog information."""

    def __init__(self, clock: Optional[Callable[[], float]] = None):
        self._clock = clock
        # oid -> clock time of the failure, oldest first.
        self._failed: OrderedDict[str, float] = OrderedDict()
        # oid -> clock time of the "no match" answer, oldest first.
        self._no_match: OrderedDict[str, float] = OrderedDict()
        # oid -> clock time of the unreadable answer, oldest first.
        self._unreadable: OrderedDict[str, float] = OrderedDict()
        # Whether the last enrich_object call that got an answer got an empty one.
        self._last_answer_empty = False
        self._paused_until: Optional[float] = None
        # Failed host calls of the cycle in progress, for its summary warning.
        self._lookup_failures: list[_LookupFailure] = []

    def _now(self) -> float:
        return self._clock() if self._clock else time.monotonic()

    def _unexpired_oids(self, record: OrderedDict[str, float], ttl: float) -> set[str]:
        if record:
            now = self._now()
            while record:
                oldest = next(iter(record))
                if now - record[oldest] < ttl:
                    break
                del record[oldest]
        return set(record)

    def _record(self, record: OrderedDict[str, float], oid: str, cap: int) -> None:
        record[oid] = self._now()
        record.move_to_end(oid)
        while len(record) > cap:
            record.popitem(last=False)

    def recently_failed_oids(self) -> set[str]:
        """Objects to leave out of the next batch. Drops expired entries."""
        return self._unexpired_oids(self._failed, SIMBAD_FAILED_SKIP_SECONDS)

    def _record_failure(self, oid: str) -> None:
        self._record(self._failed, oid, SIMBAD_FAILED_MAX_ENTRIES)

    def recent_no_match_oids(self) -> set[str]:
        """Objects SIMBAD recently had nothing for, to leave out of the next
        batch. Drops expired entries."""
        return self._unexpired_oids(self._no_match, SIMBAD_NO_MATCH_SKIP_SECONDS)

    def _record_no_match(self, oid: str) -> None:
        self._record(self._no_match, oid, SIMBAD_NO_MATCH_MAX_ENTRIES)

    def recently_unreadable_oids(self) -> set[str]:
        """Objects SIMBAD recently returned unreadable rows for, to leave out of
        the next batch. Drops expired entries."""
        return self._unexpired_oids(self._unreadable, SIMBAD_UNREADABLE_SKIP_SECONDS)

    def _record_unreadable(self, oid: str) -> None:
        self._record(self._unreadable, oid, SIMBAD_UNREADABLE_MAX_ENTRIES)

    def simbad_paused(self) -> bool:
        """True while the SIMBAD step is paused after a consecutive-failure stop."""
        if self._paused_until is not None and self._now() >= self._paused_until:
            self._paused_until = None
        return self._paused_until is not None

    def _pause(self) -> None:
        self._paused_until = self._now() + SIMBAD_PAUSE_SECONDS
        until = datetime.now(timezone.utc) + timedelta(seconds=SIMBAD_PAUSE_SECONDS)
        logger.info(f"SIMBAD step paused until {until:%Y-%m-%d %H:%M} UTC")

    def _warn_about_cycle(self, skipped: int, notes: list[str]) -> None:
        """The one SIMBAD summary a cycle may log. Silent on a good day.

        WARNING, or ERROR with the first unexpected exception's traceback if any
        failure was not upstream trouble.
        """
        failures = self._lookup_failures
        if not failures and not notes:
            return
        parts = [f"{len(failures)} lookups failed"]
        by_host: dict[str, Counter] = {}
        for failure in failures:
            by_host.setdefault(failure.host, Counter())[failure.error] += 1
        if by_host:
            detail = "; ".join(
                f"{host}: " + ", ".join(f"{n} {error}" for error, n in errors.items())
                for host, errors in by_host.items()
            )
            parts[0] += f" ({detail})"
        parts.append(f"{skipped} objects skipped as recently failed")
        message = "SIMBAD: " + "; ".join(parts + notes)
        unexpected = next((f.unexpected for f in failures if f.unexpected is not None), None)
        if unexpected is not None:
            logger.error(message, exc_info=unexpected)
        else:
            logger.warning(message)

    def _simbad_hosts(self) -> list[str]:
        """SIMBAD hosts in the order to try them: the configured one, then the other."""
        primary = get_settings().simbad_server
        if primary not in SIMBAD_HOSTS:
            logger.warning(
                f"SIMBAD_SERVER={primary!r} is not one of {list(SIMBAD_HOSTS)}; "
                f"using {SIMBAD_HOSTS[0]}"
            )
            primary = SIMBAD_HOSTS[0]
        return [primary] + [h for h in SIMBAD_HOSTS if h != primary]

    async def enrich_object(
        self,
        session: AsyncSession,
        oid: str,
        ra: float,
        dec: float,
        host: Optional[str] = None,
    ) -> bool:
        """
        Cross-match a single object against external catalogs.

        Args:
            session: Database session.
            oid: Object identifier.
            ra: Right Ascension in degrees.
            dec: Declination in degrees.
            host: SIMBAD host to ask; defaults to the configured one.

        Returns:
            True if SIMBAD answered (match or no match), False if the host
            could not be reached or exceeded SIMBAD_CALL_TIMEOUT_SECONDS.
        """
        host = host or self._simbad_hosts()[0]
        try:
            simbad_result = await asyncio.wait_for(
                self._query_simbad_host(host, ra, dec, 5.0),
                timeout=SIMBAD_CALL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.debug(
                f"SIMBAD query for {oid} on {host} exceeded "
                f"{SIMBAD_CALL_TIMEOUT_SECONDS:.0f}s; skipping"
            )
            self._lookup_failures.append(_LookupFailure(host, "CallTimeout", False))
            return False
        except SimbadUnavailable as e:
            logger.debug(f"SIMBAD host {host} unavailable for {oid}: {e}")
            self._lookup_failures.append(
                _LookupFailure(
                    host,
                    _error_class(e),
                    isinstance(e, SimbadUnreadable),
                    _unexpected_cause(e),
                )
            )
            return False

        self._last_answer_empty = simbad_result is None
        if simbad_result:
            await session.execute(
                update(Object)
                .where(Object.oid == oid)
                .values(
                    cross_match_catalog="SIMBAD",
                    cross_match_name=simbad_result["name"],
                    cross_match_type=simbad_result["otype"],
                    cross_match_distance_arcsec=simbad_result["distance_arcsec"],
                )
            )
            # Commit per object so the write transaction lasts milliseconds
            # rather than spanning every later SIMBAD call.
            await session.commit()
            logger.debug(f"{oid} matched to SIMBAD: {simbad_result['name']} ({simbad_result['otype']})")
        return True

    async def _query_simbad(
        self, ra: float, dec: float, radius_arcsec: float = 5.0
    ) -> SimbadAnswer:
        """Query SIMBAD, trying each host in turn, within SIMBAD_LOOKUP_BUDGET_SECONDS.

        The entry point for callers outside the batch step (the follow-up
        planner API), which want a plain answer and no failure bookkeeping.

        Each host gets an equal share of the time that is left, so a first host
        that never answers cannot use up the second one's turn. A host that runs
        out of time has its connection closed; nothing keeps running.

        Raises:
            SimbadUnavailable: no host gave a usable answer, so nothing is
                known about this position. SimbadUnreadable if a host returned
                rows that could not be read and no other host had a match: an
                empty answer from the mirror does not count then, as in
                enrich_batch.
        """
        unreadable: Optional[SimbadUnreadable] = None
        last_failure: Optional[SimbadUnavailable] = None
        hosts = self._simbad_hosts()
        deadline = time.monotonic() + SIMBAD_LOOKUP_BUDGET_SECONDS
        for i, host in enumerate(hosts):
            share = (deadline - time.monotonic()) / (len(hosts) - i)
            try:
                match = await asyncio.wait_for(
                    self._query_simbad_host(host, ra, dec, radius_arcsec), timeout=share
                )
            except asyncio.TimeoutError:
                last_failure = SimbadUnavailable(f"no answer within {share:.1f}s")
                logger.warning(f"SIMBAD host {host} unavailable: {last_failure}")
                continue
            except SimbadUnavailable as e:
                logger.warning(f"SIMBAD host {host} unavailable: {e}")
                last_failure = e
                if isinstance(e, SimbadUnreadable):
                    unreadable = e
                continue
            if match is None and unreadable is not None:
                break
            return SimbadAnswer(match, host)
        raise unreadable or last_failure or SimbadUnavailable("no SIMBAD host configured")

    async def _query_simbad_host(
        self, host: str, ra: float, dec: float, radius_arcsec: float = 5.0
    ) -> Optional[dict]:
        """
        Ask one SIMBAD host for the object nearest to a sky position.

        One HTTP request, and no thread: cancelling the call closes its
        connection.

        Args:
            host: SIMBAD TAP host.
            ra: Right Ascension in degrees.
            dec: Declination in degrees.
            radius_arcsec: Search radius in arcseconds.

        Returns:
            Dict with name, otype (None if SIMBAD gives no type) and
            distance_arcsec (None if it gives no position), or None if no match.

        Raises:
            SimbadUnavailable: any failure other than an empty answer. Never
                folded into None: reporting a dead host as "no match" would look
                like a healthy, empty cycle. SimbadUnreadable if the host did
                return a row, but it could not be used.
        """
        try:
            async with httpx.AsyncClient(
                verify=_ssl_context(),
                timeout=httpx.Timeout(
                    SIMBAD_READ_TIMEOUT_SECONDS, connect=SIMBAD_CONNECT_TIMEOUT_SECONDS
                ),
                follow_redirects=True,
            ) as client:
                response = await client.get(
                    SIMBAD_TAP_URL.format(host=host),
                    params={
                        "REQUEST": "doQuery",
                        "LANG": "ADQL",
                        "FORMAT": "json",
                        "QUERY": _CONE_QUERY.format(ra=ra, dec=dec, radius=radius_arcsec / 3600),
                    },
                )
            response.raise_for_status()
            answer = response.json()
            columns = [column["name"] for column in answer["metadata"]]
            rows = answer["data"]
        except Exception as e:
            first_line = (str(e).splitlines() or [""])[0][:120]
            raise SimbadUnavailable(f"{type(e).__name__}: {first_line}") from e

        if not rows:
            return None

        try:
            row = dict(zip(columns, rows[0]))
            if not row["main_id"]:
                raise ValueError("row without a main_id")
            separation = None
            if row["ra"] is not None and row["dec"] is not None:
                asked = SkyCoord(ra, dec, unit=u.deg, frame="icrs")
                found = SkyCoord(row["ra"], row["dec"], unit=u.deg, frame="icrs")
                separation = float(asked.separation(found).arcsec)
            return {
                "name": row["main_id"],
                "otype": row["otype"] or None,
                "distance_arcsec": separation,
            }
        except Exception as e:
            raise SimbadUnreadable(f"{type(e).__name__}: {e}"[:160]) from e

    async def enrich_batch(self, session: AsyncSession, objects: list[Object]):
        """Enrich a batch of objects against SIMBAD.

        Rate limiting: a real ``asyncio.sleep`` of ``SIMBAD_RATE_LIMIT_SECONDS``
        is awaited after each SIMBAD query so the service is not hammered. The
        sleep is non-blocking, so the event loop remains free for API traffic.

        FRBs are skipped: CHIME/FRB positions carry ~arcminute uncertainty, far
        larger than the 5-arcsec SIMBAD cone, so any match would be a chance
        coincidence. This mirrors the exclusion in the scheduler query and
        guards callers that reach this method by another path.

        Bounded: each call is capped at SIMBAD_CALL_TIMEOUT_SECONDS, the step
        as a whole at SIMBAD_STEP_BUDGET_SECONDS, and it gives up early after
        SIMBAD_MAX_CONSECUTIVE_TIMEOUTS timeouts in a row. No database
        transaction is held open while waiting on SIMBAD.

        After a consecutive-failure stop the step is paused for
        SIMBAD_PAUSE_SECONDS, and objects that failed because no host was
        available are skipped for SIMBAD_FAILED_SKIP_SECONDS. All failures of
        one call are reported in a single WARNING.
        """
        # Snapshot plain values, then end the caller's read transaction. The
        # SELECT that produced `objects` left one open ("idle in transaction"),
        # and it would otherwise stay open for the whole network-bound loop,
        # blocking any DDL queued behind it.
        recently_failed = self.recently_failed_oids()
        pending = [
            (obj.oid, obj.ra, obj.dec)
            for obj in objects
            if not obj.cross_match_catalog
            and obj.classification != "FRB"
            and obj.oid not in recently_failed
        ]
        await session.commit()

        if self.simbad_paused():
            logger.debug("SIMBAD step is paused; not querying")
            return 0

        self._lookup_failures = []
        notes: list[str] = []
        hosts = self._simbad_hosts()
        host_idx = 0
        answering_host = None
        enriched = 0
        timeouts = 0
        deadline = time.monotonic() + SIMBAD_STEP_BUDGET_SECONDS
        try:
            for i, (oid, ra, dec) in enumerate(pending):
                if time.monotonic() >= deadline:
                    notes.append(
                        f"step budget ({SIMBAD_STEP_BUDGET_SECONDS:.0f}s) spent with "
                        f"{len(pending) - i} objects left for the next cycle"
                    )
                    break

                failures_before = len(self._lookup_failures)
                self._last_answer_empty = False
                answered = await self.enrich_object(session, oid, ra, dec, host=hosts[host_idx])
                if not answered and host_idx + 1 < len(hosts):
                    # First failure of a host: move the rest of this cycle to the
                    # next one and retry this object there, so it is not lost.
                    notes.append(f"switched to {hosts[host_idx + 1]}")
                    host_idx += 1
                    answered = await self.enrich_object(session, oid, ra, dec, host=hosts[host_idx])

                object_failures = self._lookup_failures[failures_before:]
                rows_unreadable = any(f.answered for f in object_failures)
                matched = answered and not self._last_answer_empty
                if matched:
                    self._unreadable.pop(oid, None)
                elif rows_unreadable:
                    self._record_unreadable(oid)
                if answered:
                    enriched += 1
                    timeouts = 0
                    answering_host = hosts[host_idx]
                    self._failed.pop(oid, None)
                    # An empty answer from the mirror does not count if the
                    # first host returned rows for this object.
                    if self._last_answer_empty and not rows_unreadable:
                        self._record_no_match(oid)
                    else:
                        self._no_match.pop(oid, None)
                else:
                    if not rows_unreadable:
                        self._record_failure(oid)
                    timeouts += 1
                    if timeouts >= SIMBAD_MAX_CONSECUTIVE_TIMEOUTS:
                        notes.append(
                            f"failed {timeouts} times in a row; assuming it is "
                            f"unreachable and ending the step"
                        )
                        self._pause()
                        break
                    continue

                # SIMBAD rate limiting: space out successive queries.
                await asyncio.sleep(SIMBAD_RATE_LIMIT_SECONDS)
        finally:
            self._warn_about_cycle(len(recently_failed), notes)

        # One line per cycle, always, naming the host that actually answered.
        if answering_host:
            via = f"answered by {answering_host}"
        elif pending:
            via = f"no host answered ({', '.join(hosts)})"
        else:
            via = "no query needed"
        logger.info(f"Enriched {enriched}/{len(objects)} objects with SIMBAD data; SIMBAD {via}")
        return enriched
