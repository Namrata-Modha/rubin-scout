"""The nearest star with an IAU-approved name, from a list stored with the app.

Read from app/data/iau_star_names.json, whose source fields say where the list
came from. It holds 451 stars and leaves out names approved after 2022-04-04.
Positions are J2000 with no proper motion applied, so a fast-moving star such as
Barnard's Star is not found at the position where it is seen today.
"""

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Optional

_FILE = Path(__file__).resolve().parents[1] / "data" / "iau_star_names.json"


@lru_cache(maxsize=1)
def _stars() -> list[dict]:
    return json.loads(_FILE.read_text(encoding="utf-8"))["stars"]


def _separation_arcsec(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Great-circle separation (haversine, which stays accurate at small angles)."""
    d1, d2 = math.radians(dec1), math.radians(dec2)
    h = (
        math.sin((d2 - d1) / 2) ** 2
        + math.cos(d1) * math.cos(d2) * math.sin(math.radians(ra2 - ra1) / 2) ** 2
    )
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(h)))) * 3600


def nearest_named_star(ra: float, dec: float, radius_arcsec: float) -> Optional[dict]:
    """The nearest named star within radius_arcsec of a J2000 position in degrees.

    Returns name, designation and distance_arcsec, or None if there is none.
    Uses no network, so it works when SIMBAD does not.
    """
    separation, star = min(
        ((_separation_arcsec(ra, dec, s["ra"], s["dec"]), s) for s in _stars()),
        key=lambda pair: pair[0],
    )
    if separation > radius_arcsec:
        return None
    return {
        "name": star["name"],
        "designation": star["designation"],
        "distance_arcsec": round(separation, 2),
    }
