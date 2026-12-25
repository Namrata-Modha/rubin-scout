"""SIMBAD type descriptions and IAU star names, both read from stored files."""

import json
from pathlib import Path

import pytest

from app.models.models import Object
from app.utils.simbad_types import simbad_type_description
from app.utils.star_names import nearest_named_star

DATA = Path(__file__).resolve().parents[1] / "app" / "data"
RIGIL_KENTAURUS = (219.902066, -60.833975)
TOLIMAN = (219.896096, -60.837528)


@pytest.mark.parametrize("code, description", [
    ("s*r", "Red Supergiant"),
    ("RR?", "RR Lyrae Variable Candidate"),
    ("no-such-code", None),
    ("", None),
    (None, None),
])
def test_simbad_type_description(code, description):
    assert simbad_type_description(code) == description


@pytest.mark.parametrize("stored, code, description", [
    ("s*r", "s*r", "Red Supergiant"),
    ("no-such-code", "no-such-code", None),
    ("unknown", None, None),  # older rows, where the type was never fetched
    (None, None, None),
])
def test_the_object_keeps_the_raw_code_beside_the_description(stored, code, description):
    body = Object(oid="A", cross_match_type=stored).to_dict()
    assert body["cross_match_type"] == code
    assert body["cross_match_type_description"] == description


def test_no_star_nearby():
    assert nearest_named_star(0.0, 0.0, 300.0) is None


def test_the_radius_decides_whether_a_star_is_near():
    ra, dec = RIGIL_KENTAURUS
    north = dec + 9 / 3600
    assert nearest_named_star(ra, north, 10.0)["distance_arcsec"] == 9.0
    assert nearest_named_star(ra, north, 8.0) is None


@pytest.mark.parametrize("position, name", [
    (RIGIL_KENTAURUS, "Rigil Kentaurus"),
    (TOLIMAN, "Toliman"),
])
def test_the_nearer_of_two_close_stars_is_returned(position, name):
    """They are 16.5 arcsec apart, so both are inside a 60 arcsec radius."""
    ra, dec = position
    star = nearest_named_star(ra + 0.0001, dec, 60.0)
    assert star["name"] == name
    assert 0 < star["distance_arcsec"] < 1


def test_a_star_is_found_across_ra_zero():
    axolotl = nearest_named_star(0.0, -22.428116, 100.0)  # its RA is 359.974298
    assert axolotl["name"] == "Axólotl"
    assert axolotl["distance_arcsec"] == pytest.approx(85.5, abs=0.2)


def test_the_files_keep_their_sources():
    stars = json.loads((DATA / "iau_star_names.json").read_text(encoding="utf-8"))
    types = json.loads((DATA / "simbad_object_types.json").read_text(encoding="utf-8"))

    assert "IAU Division C Working Group on Star Names" in stars["source"]
    assert "Creative Commons Attribution" in stars["licence"]
    assert stars["version"] == "2022-04-04"
    assert len(stars["stars"]) == 451  # the number the docs and the planner state
    assert "CDS, Strasbourg" in types["source"]
    assert types["reference"].startswith("Wenger et al. 2000")
