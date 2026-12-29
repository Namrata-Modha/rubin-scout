"""The one way ingestion code adds rows to `detections`.

Two unique indexes decide what counts as the same detection (migration
f4c8a1d7b350): (oid, candid) for rows with a candid, (oid, mjd, fid, band) for
rows without one. Each insert names the index it relies on, so if that index is
ever missing the insert fails loudly instead of quietly storing copies.
"""

from collections.abc import Iterable

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Detection

# Postgres allows 32,767 parameters per statement; a row uses at most 13.
_ROWS_PER_STATEMENT = 1000


async def insert_detections(session: AsyncSession, rows: Iterable[dict]) -> int:
    """Insert detections, skipping any already stored. Returns how many were new.

    A repeat, within `rows` or against the table, is skipped without an error, so
    it cannot abort the caller's transaction. Every dict must have the same keys.
    """
    with_candid, without_candid = [], []
    for row in rows:
        (without_candid if row.get("candid") is None else with_candid).append(row)

    targets = (
        (with_candid, ["oid", "candid"], Detection.candid.is_not(None)),
        (without_candid, ["oid", "mjd", "fid", "band"], Detection.candid.is_(None)),
    )
    inserted = 0
    for group, index_elements, index_where in targets:
        for start in range(0, len(group), _ROWS_PER_STATEMENT):
            result = await session.execute(
                pg_insert(Detection)
                .values(group[start:start + _ROWS_PER_STATEMENT])
                .on_conflict_do_nothing(
                    index_elements=index_elements, index_where=index_where
                )
            )
            inserted += result.rowcount
    return inserted
