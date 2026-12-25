"""
Only ALeRCE rows have a classifier score. TNS and CHIME/FRB rows store a
placeholder in classification_probability, which must not be shown as a score or
used to filter.

The /api/alerts/recent tests run the real query on an in-memory SQLite table.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.enrichment.gw_crossmatch import GWCrossMatchService
from app.main import app
from app.models.models import GWCandidate, GWEvent, Object, has_real_score_sql, real_score

NOW = datetime.now(timezone.utc)

# (oid, broker_source, classification_probability, classifier_name, the real score)
ROWS = [
    ("tns-typed", "tns", 1.0, "spectroscopic", None),
    ("tns-untyped", "tns", 0.5, None, None),
    # What scripts/ingest_tns_cron.py makes of a TNS row it finds in ALeRCE
    ("tns-enriched", "TNS", 0.72, "lc_classifier", None),
    ("frb", "chimefrb", 1.0, None, None),
    ("alerce-high", "alerce", 0.95, "lc_classifier", 0.95),
    ("alerce-low", "ALeRCE", 0.6, "lc_classifier", 0.6),
    ("alerce-zero", "alerce", 0.0, "lc_classifier", 0.0),
    ("alerce-none", "alerce", None, "lc_classifier", None),
    ("no-source", None, 0.7, None, None),
]


@pytest.fixture
def database():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Object.__table__.create(engine)
    with Session(engine) as session:
        for oid, source, probability, classifier, _ in ROWS:
            obj = Object(
                oid=oid, ra=10.0, dec=20.0, last_detection=NOW, n_detections=1,
                classification_probability=probability, classifier_name=classifier,
                broker_source=source,
            )
            session.add(obj)
            session.flush()
            obj.broker_source = source  # the column default would replace None
        session.commit()
        yield session
    engine.dispose()


async def _get(session, path, **params):
    async def mock_db():
        yield session

    app.dependency_overrides[get_db] = mock_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(path, params=params)
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 200
    return response.json()


async def _recent(database, min_probability):
    session = MagicMock()
    session.execute = AsyncMock(side_effect=database.execute)
    return await _get(session, "/api/alerts/recent", min_probability=min_probability)


@pytest.mark.parametrize("oid, source, probability, _classifier, score", ROWS)
def test_only_alerce_rows_have_a_real_score(oid, source, probability, _classifier, score):
    assert real_score(source, probability) == score
    obj = Object(oid=oid, broker_source=source, classification_probability=probability)
    assert obj.to_dict()["has_real_score"] is (score is not None)


def test_the_sql_form_agrees_with_the_python_form(database):
    found = dict(database.execute(select(Object.oid, has_real_score_sql())).all())
    # `is`: a NULL would drop the row from both the filter and its opposite
    assert {oid: bool(v) if v is not None else None for oid, v in found.items()} == {
        oid: score is not None for oid, _, _, _, score in ROWS
    }


@pytest.mark.asyncio
async def test_min_probability_only_filters_real_scores(database):
    body = await _recent(database, 0.9)

    assert {a["oid"] for a in body["alerts"]} == {
        "tns-typed", "tns-untyped", "tns-enriched", "frb", "alerce-high", "alerce-none",
        "no-source",
    }
    assert body["total"] == 7


@pytest.mark.asyncio
async def test_min_probability_never_hides_tns_or_frb_rows(database):
    body = await _recent(database, 1.0)

    assert {"tns-typed", "tns-untyped", "tns-enriched", "frb"} <= {a["oid"] for a in body["alerts"]}
    assert not {"alerce-high", "alerce-low"} & {a["oid"] for a in body["alerts"]}


@pytest.mark.asyncio
async def test_cone_search_gives_null_instead_of_a_placeholder():
    result = MagicMock()
    result.fetchall.return_value = [
        SimpleNamespace(
            oid=oid, ra=10.0, dec=20.0, classification=None, last_detection=None,
            classification_probability=probability, broker_source=source,
            n_detections=1, cross_match_name=None, distance_arcsec=1.0,
        )
        for oid, source, probability, _, _ in ROWS
    ]
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    body = await _get(session, "/api/alerts/conesearch/query", ra=10, dec=20)

    assert {r["oid"]: r["probability"] for r in body["results"]} == {
        oid: score for oid, _, _, _, score in ROWS
    }
    assert "broker_source" in str(session.execute.await_args.args[0])


def _event_result():
    event = MagicMock()
    event.scalar_one_or_none.return_value = GWEvent(
        superevent_id="GW170817", event_time=NOW,
        properties={"ra_center": 10.0, "dec_center": 20.0, "area_90_deg2": 28},
    )
    return event


@pytest.mark.asyncio
async def test_stored_gw_candidates_give_null_instead_of_a_placeholder():
    rows = MagicMock()
    rows.all.return_value = [
        (
            GWCandidate(superevent_id="GW170817", oid=oid, distance_to_peak_arcsec=1.0),
            Object(oid=oid, broker_source=source, classification_probability=probability),
        )
        for oid, source, probability, _, _ in ROWS
    ]
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[_event_result(), rows])

    candidates = await GWCrossMatchService().get_stored_candidates(session, "GW170817")

    assert {c["oid"]: c["probability"] for c in candidates} == {
        oid: score for oid, _, _, _, score in ROWS
    }


@pytest.mark.asyncio
async def test_new_gw_candidates_give_null_instead_of_a_placeholder():
    found = MagicMock()
    found.fetchall.return_value = [
        SimpleNamespace(
            oid=oid, ra=10.0, dec=20.0, classification=None, n_detections=1,
            classification_probability=probability, broker_source=source,
            cross_match_name=None, distance_arcsec=1.0,
        )
        for oid, source, probability, _, _ in ROWS
    ]
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[_event_result(), found] + [MagicMock()] * len(ROWS))

    candidates = await GWCrossMatchService().cross_match_event(session, "GW170817")

    assert {c["oid"]: c["probability"] for c in candidates} == {
        oid: score for oid, _, _, _, score in ROWS
    }
