"""Descriptions of SIMBAD's object type codes, as SIMBAD words them.

Read from app/data/simbad_object_types.json, whose source fields say where the
table came from. Nothing is added here: a code that is not in it has no
description.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

_FILE = Path(__file__).resolve().parents[1] / "data" / "simbad_object_types.json"


@lru_cache(maxsize=1)
def _types() -> dict[str, dict]:
    return json.loads(_FILE.read_text(encoding="utf-8"))["types"]


def simbad_type_description(code: Optional[str]) -> Optional[str]:
    """For example "Red Supergiant" for "s*r"; None for an unknown code."""
    entry = _types().get(code) if code else None
    return entry["description"] if entry else None
