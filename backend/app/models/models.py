"""SQLAlchemy ORM models for Rubin Scout."""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, relationship

from app.utils.simbad_types import simbad_type_description


class Base(DeclarativeBase):
    pass


def tns_classified(
    broker_source: Optional[str],
    classification: Optional[str],
    sub_classification: Optional[str],
    classifier_name: Optional[str],
) -> Optional[bool]:
    """Whether TNS gives a type for this object; None if it is not a TNS object.

    TNS rows have no classifier score: classification_probability holds a
    placeholder (1.0 with a type, 0.5 without). A TNS type outside our own class
    list is only in sub_classification, which can also hold an ALeRCE class.
    """
    if (broker_source or "").lower() != "tns":
        return None
    return bool(classification or (sub_classification and classifier_name != "lc_classifier"))


# The only source whose classification_probability is a classifier's score.
_SCORED_SOURCE = "alerce"


def real_score(
    broker_source: Optional[str], classification_probability: Optional[float]
) -> Optional[float]:
    """The row's classifier score, or None if what it stores is not a score.

    TNS rows store 1.0 or 0.5 and CHIME/FRB rows 1.0 as placeholders. A TNS row
    enriched by scripts/ingest_tns_cron.py can hold an ALeRCE score, but it
    counts as having none: that score is for the ALeRCE class in
    sub_classification, not for the TNS type, and TNS updates used to put the
    placeholder back without changing classifier_name, so in stored rows the two
    cannot be told apart. Its ALeRCE scores are kept in classification_probabilities.
    """
    if (broker_source or "").lower() != _SCORED_SOURCE:
        return None
    return classification_probability


def has_real_score_sql():
    """The SQL form of ``real_score(...) is not None``. Never NULL."""
    return and_(
        func.lower(func.coalesce(Object.broker_source, "")) == _SCORED_SOURCE,
        Object.classification_probability.is_not(None),
    )


class Object(Base):
    """An astronomical source tracked across multiple detections."""
    __tablename__ = "objects"

    oid = Column(String, primary_key=True)
    ra = Column(Float, nullable=False)
    dec = Column(Float, nullable=False)
    first_detection = Column(DateTime(timezone=True))
    last_detection = Column(DateTime(timezone=True))
    n_detections = Column(Integer, default=0)
    classification = Column(String, index=True)
    classification_probability = Column(Float)
    sub_classification = Column(String)
    classifier_name = Column(String)
    classifier_version = Column(String)
    cross_match_catalog = Column(String)
    cross_match_name = Column(String)
    cross_match_type = Column(String)
    cross_match_distance_arcsec = Column(Float)
    host_galaxy_name = Column(String)
    host_galaxy_redshift = Column(Float)
    dispersion_measure = Column(Float, nullable=True)
    # Per-axis sky-localization uncertainty, DEGREES ON SKY (great-circle
    # angular width), 1-sigma. Populated for CHIME/FRB rows from VizieR
    # e_RAJ2000 / e_DEJ2000 (J/ApJS/257/59/table2); NULL for optical sources
    # whose positions are effectively exact for cross-matching.
    #
    # UNIT CONVENTION (resolved empirically): ra_err_deg is an ON-SKY angle, NOT
    # degrees of RA coordinate. Across the full VizieR table e_RAJ2000 is flat
    # with declination (correlation with |dec| = 0.002; mean ~0.16 deg in every
    # |dec| bin including 60-90 deg), and its median ~11 arcmin matches CHIME's
    # ~15 arcmin beam scale. Were it degrees-of-RA it would inflate as 1/cos(dec)
    # at high dec, and applying cos(dec) would shrink it to ~5 arcmin, below the
    # instrument scale. => Do NOT apply a cos(dec) correction; the stored value
    # is already the on-sky width and can be used directly as a match radius.
    #
    # Catalog 1 tabulates the extent of the 68% confidence interval NEAREST the
    # strongest detection beam. The true regions are disjoint contours that can
    # include near side lobes (published on TNS). The stored value is therefore
    # a single-beam 68% half-width, NOT the full localization region.
    ra_err_deg = Column(Float, nullable=True)
    dec_err_deg = Column(Float, nullable=True)
    broker_source = Column(String, default="tns")
    alert_url = Column(String)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)

    detections = relationship("Detection", back_populates="object", cascade="all, delete-orphan")
    probabilities = relationship("ClassificationProbability", back_populates="object", cascade="all, delete-orphan")

    def to_dict(self):
        # Older rows hold "unknown" where the type was never fetched.
        simbad_type = None if self.cross_match_type == "unknown" else self.cross_match_type
        return {
            "oid": self.oid,
            "ra": self.ra,
            "dec": self.dec,
            "first_detection": self.first_detection.isoformat() if self.first_detection else None,
            "last_detection": self.last_detection.isoformat() if self.last_detection else None,
            "n_detections": self.n_detections,
            "classification": self.classification,
            # A placeholder, not a score, unless has_real_score is true.
            "classification_probability": self.classification_probability,
            "has_real_score": (
                real_score(self.broker_source, self.classification_probability) is not None
            ),
            "sub_classification": self.sub_classification,
            "tns_classified": tns_classified(
                self.broker_source, self.classification,
                self.sub_classification, self.classifier_name,
            ),
            "cross_match_name": self.cross_match_name,
            "cross_match_type": simbad_type,
            "cross_match_type_description": simbad_type_description(simbad_type),
            "host_galaxy_name": self.host_galaxy_name,
            "host_galaxy_redshift": self.host_galaxy_redshift,
            "dispersion_measure": self.dispersion_measure,
            "ra_err_deg": self.ra_err_deg,
            "dec_err_deg": self.dec_err_deg,
            "broker_source": self.broker_source,
            "alert_url": self.alert_url,
        }


class Detection(Base):
    """A single brightness measurement of an object at a point in time."""
    __tablename__ = "detections"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    oid = Column(String, ForeignKey("objects.oid", ondelete="CASCADE"), nullable=False)
    candid = Column(BigInteger)
    mjd = Column(Float, nullable=False)
    detection_time = Column(DateTime(timezone=True), nullable=False)
    fid = Column(Integer)
    band = Column(String)
    magpsf = Column(Float)
    sigmapsf = Column(Float)
    ra = Column(Float)
    dec = Column(Float)
    isdiffpos = Column(String)
    rb = Column(Float)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)

    object = relationship("Object", back_populates="detections")

    # What counts as the same detection. Same names as migration f4c8a1d7b350,
    # which explains both. Insert through app.ingestion.detections.
    __table_args__ = (
        Index(
            "uq_detections_oid_candid", "oid", "candid",
            unique=True,
            postgresql_where=candid.is_not(None),
        ),
        Index(
            "uq_detections_oid_mjd_fid_band", "oid", "mjd", "fid", "band",
            unique=True,
            postgresql_where=candid.is_(None),
            postgresql_nulls_not_distinct=True,
        ),
    )

    def to_dict(self):
        return {
            "mjd": self.mjd,
            "detection_time": self.detection_time.isoformat() if self.detection_time else None,
            "band": self.band,
            "fid": self.fid,
            "magpsf": self.magpsf,
            "sigmapsf": self.sigmapsf,
            "ra": self.ra,
            "dec": self.dec,
        }


class ClassificationProbability(Base):
    """Classification probability for a given object from a specific classifier."""
    __tablename__ = "classification_probabilities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    oid = Column(String, ForeignKey("objects.oid", ondelete="CASCADE"), nullable=False)
    classifier_name = Column(String, nullable=False)
    classifier_version = Column(String)
    class_name = Column(String, nullable=False)
    probability = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)

    object = relationship("Object", back_populates="probabilities")

    __table_args__ = (
        UniqueConstraint("oid", "classifier_name", "class_name"),
    )


class Subscription(Base):
    """User notification subscription with filter criteria."""
    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    user_email = Column(String, nullable=False)
    filter_config = Column(JSONB, default={})
    notification_method = Column(String, default="email")
    webhook_url = Column(String)
    slack_channel = Column(String)
    active = Column(Boolean, default=True)
    last_notified_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)


class GWEvent(Base):
    """A gravitational wave event from LIGO/Virgo/KAGRA."""
    __tablename__ = "gw_events"

    superevent_id = Column(String, primary_key=True)
    event_time = Column(DateTime(timezone=True))
    far = Column(Float)
    skymap_url = Column(String)
    classification = Column(JSONB)
    properties = Column(JSONB)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)

    # Soft retirement. Set when GWOSC stops serving this superevent_id (it was
    # renamed, or withdrawn). The row is kept, never deleted, because it may
    # carry locally computed candidates/skymap data and is the only record the
    # retired ID ever existed. `superseded_by` is populated ONLY from GWOSC's
    # own documented rename history -- a retired row with no successor means a
    # human still has to decide. See reconcile_retired_events().
    retired_at = Column(DateTime(timezone=True))
    superseded_by = Column(String, ForeignKey("gw_events.superevent_id", ondelete="SET NULL"))

    candidates = relationship(
        "GWCandidate",
        back_populates="event",
        cascade="all, delete-orphan",
        foreign_keys="GWCandidate.superevent_id",
    )


class GWCandidate(Base):
    """An optical counterpart candidate for a GW event."""
    __tablename__ = "gw_candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    superevent_id = Column(String, ForeignKey("gw_events.superevent_id"), nullable=False)
    oid = Column(String, ForeignKey("objects.oid"), nullable=False)
    probability_in_skymap = Column(Float)
    distance_to_peak_arcsec = Column(Float)
    notes = Column(Text)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)

    event = relationship("GWEvent", back_populates="candidates")

    __table_args__ = (
        UniqueConstraint("superevent_id", "oid"),
    )


class IngestionLog(Base):
    """Track ingestion runs for monitoring and deduplication."""
    __tablename__ = "ingestion_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source = Column(String, nullable=False)
    query_params = Column(JSONB)
    objects_ingested = Column(Integer, default=0)
    started_at = Column(DateTime(timezone=True), default=datetime.utcnow)
    # When the run actually finished. Literal wall-clock time for EVERY
    # source -- never overload this with anything else, or cross-source
    # duration reporting silently produces nonsense (see cursor_position).
    completed_at = Column(DateTime(timezone=True))
    # How far a resumable source advanced its ingestion cursor, for sources
    # that page through a moving time window rather than refetching a fixed
    # set. Set only on a run that fully drained its window, so the next run
    # can resume from exactly here; NULL on partial/failed runs, which must
    # retry their window rather than skip past it, and NULL for sources with
    # no cursor at all (TNS, ALeRCE, CHIME, Fink/ZTF).
    cursor_position = Column(DateTime(timezone=True))
    status = Column(String, default="running")
    error_message = Column(Text)


class AlertSource(Base):
    """Registry of broker / data-source systems that produce live alerts.

    One row per upstream feed (e.g. Fink/ZTF, CHIME/FRB, TNS, ALeRCE).
    ``name`` is the stable machine key used throughout ingestion code;
    ``display_name`` is the human-readable label shown in the UI.
    """
    __tablename__ = "alert_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Stable machine key — e.g. "fink_ztf", "chime_frb", "tns"
    name = Column(String, nullable=False, unique=True)
    # Human-readable label — e.g. "Fink (ZTF)", "CHIME/FRB"
    display_name = Column(String, nullable=False)
    # Broad category: "broker" | "catalog" | "voevent" | "stream"
    source_type = Column(String, nullable=True)
    # Base URL of the upstream REST / VOEvent API
    base_url = Column(String, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    # Arbitrary per-source config (auth tokens, poll intervals, …)
    config = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow,
                        onupdate=datetime.utcnow)

    alerts = relationship("AlertLive", back_populates="source",
                          cascade="all, delete-orphan")


class AlertLive(Base):
    """A single live alert event ingested from an upstream broker or catalog.

    ``external_id`` is the broker-assigned identifier (ZTF objectId,
    CHIME tns_name, TNS internal name, …).  The composite unique constraint
    on (source_id, external_id) prevents duplicate ingestion.

    ``raw_payload`` holds only the broker fields the site uses, listed in
    app/utils/alert_payload.py; the other fields are not kept. Rows stored
    before 2026-12-29 still hold the full payload.  ``oid`` is populated once the alert
    has been cross-matched to the unified objects table.
    """
    __tablename__ = "alerts_live"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("alert_sources.id", ondelete="CASCADE"),
                       nullable=False)
    # Broker-native identifier — unique within a source
    external_id = Column(String, nullable=False)
    ra = Column(Float, nullable=True)
    dec = Column(Float, nullable=True)
    # Fink classification string or FRB / transient type label
    alert_type = Column(String, nullable=True)
    classification = Column(String, nullable=True)
    # Top classifier score (0–1); NULL when not available
    classification_score = Column(Float, nullable=True)
    # The broker fields the site uses, not the full payload (see above)
    raw_payload = Column(JSONB, nullable=True)
    # Julian date of the originating observation (NULL for push-only sources)
    jd = Column(Float, nullable=True)
    # Timestamp of the upstream detection event
    detected_at = Column(DateTime(timezone=True), nullable=True)
    # Timestamp this row was written into the DB
    ingested_at = Column(DateTime(timezone=True), nullable=False,
                         default=datetime.utcnow, server_default="now()")
    # FK populated after cross-match to unified objects table
    oid = Column(String, ForeignKey("objects.oid", ondelete="SET NULL"),
                 nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)

    source = relationship("AlertSource", back_populates="alerts")

    __table_args__ = (
        UniqueConstraint("source_id", "external_id",
                         name="uq_alerts_live_source_external"),
        # GET /api/alerts/live orders by detected_at DESC. Plain ascending
        # btree: Postgres scans it backward. Declared here with the same name
        # as migration d8b2f4a96c13. That the two match was verified once
        # against a real Postgres, not enforced on every run.
        Index("ix_alerts_live_detected_at", "detected_at"),
    )
