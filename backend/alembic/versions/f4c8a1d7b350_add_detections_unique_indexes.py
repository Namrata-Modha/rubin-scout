"""add_detections_unique_indexes

`detections` had no unique rule except its primary key, so the CHIME/FRB job's
ON CONFLICT DO NOTHING never found a conflict and every successful run added
another copy of all 600 bursts. This adds the two rules that were missing:

  uq_detections_oid_candid            (oid, candid) WHERE candid IS NOT NULL
  uq_detections_oid_mjd_fid_band      (oid, mjd, fid, band) NULLS NOT DISTINCT
                                      WHERE candid IS NULL

There is deliberately no rule on (oid, mjd, fid) for rows that have a candid:
production holds real ALeRCE rows that share those three values. `band` is in
the second index because TNS photometry is stored with band set and fid null,
so two filters can share one mjd. NULLS NOT DISTINCT is required because an FRB
row has both fid and band null, and by default nulls never conflict. It needs
Postgres 15 or later.

THIS RUNS ON PRODUCTION BY ITSELF, on the deploy that follows a merge. It is one
transaction: either everything below happens or nothing does.

  1. Stop if any (oid, candid) pair repeats. Those rows are never deleted here.
  2. Stop if two rows without a candid share (oid, mjd, fid, band) but hold
     DIFFERENT values. Those are not copies, and choosing one would destroy a
     measurement.
  3. Delete exact copies among rows without a candid, keeping the lowest id, and
     log how many went.
  4. Create both indexes.

NOT REVERSIBLE IN FULL: downgrade() drops the two indexes. The deleted copies
are not restored. Each was identical to the row that was kept, apart from its id
and created_at.

TIMESCALE: a unique index on a hypertable must contain the partition column
(detection_time), so neither index can exist on one. init.sql used to make
`detections` a hypertable and no longer does. A database still in that state is
refused with an explanation. (No supported setup reaches this point on one:
`alembic upgrade head` after init.sql already fails at the first migration,
because the tables exist.)

Revision ID: f4c8a1d7b350
Revises: d8b2f4a96c13
Create Date: 2026-12-29 00:00:00.000000

"""
import logging
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'f4c8a1d7b350'
down_revision: Union[str, None] = 'd8b2f4a96c13'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger('alembic.runtime.migration')

CANDID_INDEX = 'uq_detections_oid_candid'
NO_CANDID_INDEX = 'uq_detections_oid_mjd_fid_band'

HAS_TIMESCALE = "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb')"

IS_HYPERTABLE = """
SELECT EXISTS (
    SELECT 1 FROM timescaledb_information.hypertables
    WHERE hypertable_schema = current_schema() AND hypertable_name = 'detections'
)
"""

REPEATED_CANDIDS = """
SELECT count(*) FROM (
    SELECT 1 FROM detections
    WHERE candid IS NOT NULL
    GROUP BY oid, candid
    HAVING count(*) > 1
) AS repeated
"""

# GROUP BY and DISTINCT both treat nulls as equal, as the index does.
DIFFERING_REPEATS = """
SELECT count(*) FROM (
    SELECT 1 FROM detections
    WHERE candid IS NULL
    GROUP BY oid, mjd, fid, band
    HAVING count(DISTINCT ROW(detection_time, magpsf, sigmapsf, ra, dec, isdiffpos, rb)) > 1
) AS differing
"""

DELETE_COPIES = """
DELETE FROM detections AS d
USING (
    SELECT id, row_number() OVER (PARTITION BY oid, mjd, fid, band ORDER BY id) AS copy_number
    FROM detections
    WHERE candid IS NULL
) AS ranked
WHERE d.id = ranked.id AND ranked.copy_number > 1
"""

CREATE_CANDID_INDEX = f"""
CREATE UNIQUE INDEX {CANDID_INDEX}
ON detections (oid, candid)
WHERE candid IS NOT NULL
"""

CREATE_NO_CANDID_INDEX = f"""
CREATE UNIQUE INDEX {NO_CANDID_INDEX}
ON detections (oid, mjd, fid, band) NULLS NOT DISTINCT
WHERE candid IS NULL
"""


def upgrade() -> None:
    bind = op.get_bind()

    if bind.scalar(sa.text(HAS_TIMESCALE)) and bind.scalar(sa.text(IS_HYPERTABLE)):
        raise RuntimeError(
            'detections is a TimescaleDB hypertable, which cannot hold the unique '
            'indexes this migration adds. Nothing was changed. This is an old local '
            'database made by an earlier sql/init.sql: recreate it, or copy '
            'detections into a plain table, then run the migration again.'
        )

    # The old version of the app is still running during a deploy, and an ALeRCE
    # run holds one transaction open while it downloads light curves. Wait for it
    # rather than be cut off by a server default. Reads are not blocked.
    op.execute("SET LOCAL lock_timeout = '10min'")
    op.execute("SET LOCAL statement_timeout = '15min'")
    op.execute('LOCK TABLE detections IN SHARE ROW EXCLUSIVE MODE')

    repeated = bind.scalar(sa.text(REPEATED_CANDIDS))
    if repeated:
        raise RuntimeError(
            f'{repeated} (oid, candid) pair(s) appear more than once in detections. '
            'Nothing was changed. Rows with a candid are never deleted by this '
            'migration; look at them and decide which to keep, then run it again.'
        )

    differing = bind.scalar(sa.text(DIFFERING_REPEATS))
    if differing:
        raise RuntimeError(
            f'{differing} group(s) of detections without a candid share '
            '(oid, mjd, fid, band) but hold different values, so they are not '
            'copies. Nothing was changed. Look at them and decide which to keep, '
            'then run it again.'
        )

    deleted = bind.execute(sa.text(DELETE_COPIES)).rowcount
    logger.info('Deleted %d repeated detections that had no candid', deleted)

    op.execute(CREATE_CANDID_INDEX)
    op.execute(CREATE_NO_CANDID_INDEX)


def downgrade() -> None:
    # Drops the rules only. The copies deleted by upgrade() are not restored.
    op.drop_index(NO_CANDID_INDEX, table_name='detections')
    op.drop_index(CANDID_INDEX, table_name='detections')
