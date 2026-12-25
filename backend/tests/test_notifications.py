"""
What notifications say and which objects they leave out.

Nothing is sent: the HTTP client and the SMTP class are replaced by recorders.
"""

import json
from datetime import datetime, timezone

import pytest

from app.models.models import Object
from app.notifications import service
from app.notifications.service import NotificationService

ALERCE_URL = "https://alerce.online/object/"


def _obj(oid, broker_source, probability, classification="SNIa", **extra):
    return Object(
        oid=oid, broker_source=broker_source, classification_probability=probability,
        classification=classification, ra=10.0, dec=20.0, n_detections=1,
        last_detection=datetime(2026, 12, 1, tzinfo=timezone.utc), **extra,
    )


@pytest.fixture
def objects():
    return [
        _obj("SN2026aaa", "tns", 1.0),
        _obj("AT2026bbb", "tns", 0.5, classification=None),
        _obj("AT2026ccc", "tns", 1.0, classification=None, sub_classification="Galaxy"),
        _obj("FRB20180725A", "chimefrb", 1.0, classification="FRB"),
        _obj("ZTF26ddd", "alerce", 0.72),
        _obj("ZTF26eee", "ALeRCE", None),
    ]


@pytest.fixture
def posted(monkeypatch):
    """The (url, payload) pairs that would have been posted."""
    calls = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, json, timeout):
            calls.append((url, json))

            class Response:
                def raise_for_status(self):
                    pass

            return Response()

    monkeypatch.setattr(service.httpx, "AsyncClient", Client)
    return calls


def _check_text(lines):
    """One line of text per object: no invented percentage, no wrong link."""
    assert len(lines) == 6
    by_oid = {
        oid: next(line for line in lines if oid in line)
        for oid in (
            "SN2026aaa", "AT2026bbb", "AT2026ccc", "FRB20180725A", "ZTF26ddd", "ZTF26eee",
        )
    }
    assert "SNIa (classified)" in by_oid["SN2026aaa"]
    assert "not yet classified" in by_oid["AT2026bbb"]
    assert "Galaxy (classified)" in by_oid["AT2026ccc"]
    assert "FRB (listed in CHIME/FRB Catalog 1)" in by_oid["FRB20180725A"]
    assert "SNIa (72%)" in by_oid["ZTF26ddd"]
    assert [oid for oid, line in by_oid.items() if "%" in line] == ["ZTF26ddd"]
    assert [oid for oid, line in by_oid.items() if ALERCE_URL + oid in line] == [
        "ZTF26ddd", "ZTF26eee",
    ]
    assert not any("None" in line or "N/A" in line for line in lines)


@pytest.mark.asyncio
async def test_slack_message(posted, objects):
    await NotificationService()._send_slack("https://hooks.example/x", "Sub", objects)

    [(url, payload)] = posted
    assert url == "https://hooks.example/x"
    _check_text([
        block["text"]["text"] for block in payload["blocks"] if block["type"] == "section"
    ])


def test_email_message(monkeypatch, objects):
    sent = []

    class SMTP:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def starttls(self):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(service.smtplib, "SMTP", SMTP)
    monkeypatch.setattr(service.settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(service.settings, "smtp_user", "")

    NotificationService()._send_email("a@example.com", "Sub", objects)

    [msg] = sent
    body = msg.get_payload()[0].get_payload(decode=True).decode("utf-8")
    _check_text([line for line in body.splitlines() if "RA=" in line])


@pytest.mark.asyncio
async def test_webhook_message(posted, objects):
    await NotificationService()._send_webhook("https://example.com/hook", "Sub", objects)

    [(_, payload)] = posted
    json.dumps(payload)  # it can be sent as JSON
    assert {a["oid"]: (a["probability"], a["alerce_url"]) for a in payload["alerts"]} == {
        "SN2026aaa": (None, None),
        "AT2026bbb": (None, None),
        "AT2026ccc": (None, None),
        "FRB20180725A": (None, None),
        "ZTF26ddd": (0.72, ALERCE_URL + "ZTF26ddd"),
        "ZTF26eee": (None, ALERCE_URL + "ZTF26eee"),
    }


def test_min_probability_only_filters_alerce_scores(objects):
    objects.append(_obj("ZTF26fff", "alerce", 0.95))
    objects.append(_obj("ZTF26ggg", "alerce", 0.0))

    kept = NotificationService()._filter_objects(objects, {"min_probability": 0.9})

    assert [o.oid for o in kept] == [
        "SN2026aaa", "AT2026bbb", "AT2026ccc", "FRB20180725A", "ZTF26eee", "ZTF26fff",
    ]


@pytest.mark.parametrize("simbad_type, excluded", [
    ("RR*", True),
    ("EB*", True),
    ("V*", True),
    ("G", False),
    ("s*r", False),
    ("RR?", False),  # a candidate
    ("V*?", False),  # a candidate; contains "V*"
    ("HV*", False),  # a high velocity star; contains "V*"
    (None, False),
])
def test_exclude_known_variables(simbad_type, excluded):
    obj = _obj("ZTF26ddd", "alerce", 0.9, cross_match_type=simbad_type)
    service_ = NotificationService()

    assert service_._filter_objects([obj], {"exclude_known_variables": True}) == (
        [] if excluded else [obj]
    )
    assert service_._filter_objects([obj], {}) == [obj]


def test_the_variable_star_codes_are_all_in_the_simbad_table():
    from app.utils.simbad_types import simbad_type_description

    assert len(service.VARIABLE_STAR_TYPES) == 25
    assert all(simbad_type_description(code) for code in service.VARIABLE_STAR_TYPES)
    assert not any(code.endswith("?") for code in service.VARIABLE_STAR_TYPES)
