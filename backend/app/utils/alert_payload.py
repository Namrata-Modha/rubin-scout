"""Which Fink fields `alerts_live.raw_payload` keeps, one list per survey.

Fink sends about 140 fields for a Rubin alert and 85 for a ZTF one. Only the
fields below are stored. THE REST ARE NOT KEPT ANYWHERE: getting one back means
asking Fink for the alert again.

These are the fields the alert detail page reads (app/api/alerts_live.py). To
show another one, add it here first; it will only exist on alerts stored after
that. A test fails if the page reads a field that is not listed.

Rows stored before 2026-12-29 still hold the full payload.
"""

LSST_KEPT_KEYS = frozenset({
    "r:diaObjectId", "r:ra", "r:dec", "r:midpointMjdTai", "r:band",
    "r:psfFlux", "r:psfFluxErr", "r:snr", "r:reliability", "r:reliabilityVersion",
    "f:clf_cats_score", "f:clf_snnSnVsOthers_score", "f:clf_earlySNIa_score",
    "f:xm_simbad_otype",
    "f:xm_tns_fullname", "f:xm_tns_type", "f:xm_tns_redshift",
    "f:xm_gaiadr3_DR3Name", "f:xm_gaiadr3_Plx",
    "f:xm_legacydr8_zphot", "f:xm_legacydr8_pstar",
    "f:xm_vsx_Type", "f:xm_gcvs_type", "f:xm_spicy_class",
    "f:xm_x3hsp_type", "f:xm_x4lac_type",
    "f:xm_mangrove_2MASS_name", "f:xm_mangrove_HyperLEDA_name", "f:xm_mangrove_lum_dist",
    # Not shown on the site. Small, and useful for later checks: the CATS class
    # number, and when Rubin finished processing the alert.
    "f:clf_cats_class", "r:timeProcessedMjdTai",
})

ZTF_KEPT_KEYS = frozenset({
    "i:objectId", "i:ra", "i:dec", "i:jd",
    "i:magpsf", "i:sigmapsf", "i:magzpsci", "i:diffmaglim", "i:rb", "i:drb",
    "d:snn_sn_vs_all", "d:snn_snia_vs_nonia", "d:rf_kn_vs_nonkn", "d:slsn_score",
    "v:constellation", "v:firstdate", "v:lastdate", "v:lapse", "v:classification",
    "d:cdsxmatch", "d:tns", "d:vsx",
    "d:mangrove_2MASS_name", "d:mangrove_HyperLEDA_name", "d:mangrove_lum_dist",
    "i:classtar", "i:distnr", "i:magnr", "i:ndethist", "i:nmtchps",
})

# Fink writes these in place of a real cross-match value: "Fail" when its own
# lookup did not resolve, and the string "nan" where a pandas NaN was
# stringified upstream. Neither is information about the sky.
_XM_ABSENT = frozenset({"", "fail", "nan"})


def is_absent_xm_string(value) -> bool:
    """True if an f:xm_* value is one of the strings that mean "no match"."""
    return isinstance(value, str) and value.strip().lower() in _XM_ABSENT


def trim_payload(alert: dict, kept_keys: frozenset[str]) -> dict:
    """The part of a Fink alert worth storing.

    Drops unlisted fields, nulls, and f:xm_* strings that mean "no match". Every
    other value is kept exactly as received, including 0 and the -1.0 Fink uses
    for "not scored". Call it only when saving: validation, classification,
    scores and dates come from the full alert.
    """
    return {
        key: value
        for key, value in alert.items()
        if key in kept_keys
        and value is not None
        and not (key.startswith("f:xm_") and is_absent_xm_string(value))
    }
