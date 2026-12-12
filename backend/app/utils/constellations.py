"""The constellation a sky position lies in, from the 88 official IAU boundaries.

Computed on the server with astropy (``get_constellation`` reads a boundary table
that ships inside astropy, so it needs no network and no database column). It is
cheap -- a few milliseconds for a page of 100 positions -- so responses compute it
when they are built instead of storing it.

A position extremely close to a border can fall in the neighbouring constellation;
the boundaries are defined for the B1875 epoch and astropy precesses the position
to it. No accuracy figure is claimed here or on the site.

Anything that is not a usable position (missing, not a number, not finite, RA
outside 0-360, Dec outside -90 to 90) gets ``None``, never a made-up name: the
site hides the label rather than guess.
"""

import logging
import math
from numbers import Real
from typing import Any, Iterable, Optional, Union

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord, get_constellation

logger = logging.getLogger(__name__)

Name = Optional[str]

# astropy's boundary table spells a few names differently from the IAU, and one has a
# trailing space. Show the official spelling (Boötes is already right as returned).
_OFFICIAL_SPELLING = {
    "Ophiucus": "Ophiuchus",
    "Chamaleon": "Chamaeleon",
    "Pisces Austrinus": "Piscis Austrinus",
}


def _official(name: Any) -> str:
    text = str(name).strip()
    return _OFFICIAL_SPELLING.get(text, text)


def _degrees(value: Any) -> Optional[float]:
    """``value`` as a finite float, or None. Text and booleans are not numbers here."""
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _usable(ra: Optional[float], dec: Optional[float]) -> bool:
    return ra is not None and dec is not None and 0.0 <= ra <= 360.0 and -90.0 <= dec <= 90.0


def _is_many(value: Any) -> bool:
    return isinstance(value, (list, tuple, np.ndarray))


def constellation_of(ra: Any, dec: Any) -> Union[Name, list[Name]]:
    """Full constellation name for RA/Dec in degrees (ICRS), or None.

    Give two numbers for one answer, or two equal-length lists (or arrays) for a
    list of answers in the same order and of the same length. The lookup is one
    vectorised astropy call however many positions there are. RA 360 is the same
    as RA 0.
    """
    if not (_is_many(ra) or _is_many(dec)):
        return _lookup([ra], [dec])[0]
    if not (_is_many(ra) and _is_many(dec)) or len(ra) != len(dec):
        raise ValueError("ra and dec must both be lists of the same length")
    return _lookup(ra, dec)


def _lookup(ras: Iterable[Any], decs: Iterable[Any]) -> list[Name]:
    ras = [_degrees(r) for r in ras]
    decs = [_degrees(d) for d in decs]
    names: list[Name] = [None] * len(ras)
    usable = [i for i, (r, d) in enumerate(zip(ras, decs)) if _usable(r, d)]
    if not usable:
        return names
    try:
        coords = SkyCoord(
            ra=np.array([ras[i] for i in usable]) * u.deg,
            dec=np.array([decs[i] for i in usable]) * u.deg,
            frame="icrs",
        )
        for i, name in zip(usable, get_constellation(coords)):
            names[i] = _official(name)
    except Exception as exc:  # a label must never take a page down
        logger.warning(
            "Constellation lookup failed for %d position(s): %s", len(usable), type(exc).__name__
        )
        return [None] * len(ras)
    return names


def add_constellation(rows: list[dict], ra_key: str = "ra", dec_key: str = "dec") -> list[dict]:
    """Set ``row["constellation"]`` on each dict from its RA/Dec (None if unusable).

    One vectorised lookup for the whole list. Changes the rows in place, adds only
    the one key, and returns the same list.
    """
    names = constellation_of([r.get(ra_key) for r in rows], [r.get(dec_key) for r in rows])
    for row, name in zip(rows, names):
        row["constellation"] = name
    return rows
