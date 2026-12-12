"""Nearest-neighbour search: an exact scan for small agents, the HNSW index for large ones.

PostgreSQL cannot make this choice itself. It does not count the cost of unpacking each stored vector, so it
always prefers the scan.
"""

import math
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import ColumnElement, bindparam, func, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

_MIN_INDEXED = 2000  # below this a scan is fast, and exact
_INDEX_ROW_COST = 5  # visiting a row through the index, relative to scanning one
_BATCH_SCAN_LIMIT = 5000  # a batch unpacks each vector once, so scanning stays cheaper for longer
_BATCH = 100
_SEARCH_EFFORT = "400"  # lower values are little faster, and sometimes miss the best match

TABLE_SIZE: ColumnElement[float] = literal_column(
    "(SELECT reltuples FROM pg_class WHERE oid = 'memories'::regclass)"
)


def index_pays_off(own: int, table: float, wanted: int) -> bool:
    """Whether the index finds ``wanted`` of ``own`` rows faster than reading all of them.

    The index covers every agent, so it must pass over about ``table / own`` rows for each one it keeps.
    """
    return own >= _MIN_INDEXED and own * own > _INDEX_ROW_COST * wanted * max(table, own)


@asynccontextmanager
async def index_scan(db: AsyncSession) -> AsyncIterator[None]:
    """Make queries ordered by distance use the index, and scan on until enough rows pass their filters."""
    settings = {
        "hnsw.iterative_scan": "strict_order",
        "hnsw.ef_search": _SEARCH_EFFORT,
        "enable_sort": "off",
        "jit": "off",
    }
    await db.execute(select(*(func.set_config(k, v, True) for k, v in settings.items())))
    yield
    # After an error the transaction is lost, and these settings with it.
    await db.execute(select(func.set_config("enable_sort", "on", True)))


_FILTER = """m.agent_id = :agent_id AND m.type = ANY(CAST(:types AS text[])) AND m.state <> 'archived'
    AND m.embedding IS NOT NULL AND m.embedding_model = :model"""
_QUESTIONS = """question AS MATERIALIZED (
    SELECT k, v::vector AS v FROM unnest(CAST(:keys AS int[]), CAST(:vectors AS text[])) AS q(k, v)
)"""
_INDEXED = text(f"""
WITH {_QUESTIONS}
SELECT question.k, near.id, near.distance FROM question CROSS JOIN LATERAL (
    SELECT m.id, m.embedding <=> question.v AS distance FROM memories m
    WHERE {_FILTER} ORDER BY m.embedding <=> question.v LIMIT :wanted
) near ORDER BY question.k, near.distance
""")  # noqa: S608 - only constants are interpolated
_SCANNED = text(f"""
WITH {_QUESTIONS}, candidate AS MATERIALIZED (
    SELECT m.id, l2_normalize(m.embedding) AS v FROM memories m WHERE {_FILTER}
)
SELECT question.k, near.id, near.distance FROM question CROSS JOIN LATERAL (
    SELECT c.id, c.v <=> question.v AS distance FROM candidate c ORDER BY 2 LIMIT :wanted
) near ORDER BY question.k, near.distance
""")  # noqa: S608 - only constants are interpolated


async def nearest(
    db: AsyncSession,
    agent_id: uuid.UUID,
    vectors: Sequence[Sequence[float]],
    *,
    types: Sequence[str],
    model: str,
    wanted: int,
    own: int,
    table: float,
) -> list[list[tuple[uuid.UUID, float]]]:
    """The nearest active memories to each vector, with their cosine similarity, best first."""
    found: list[list[tuple[uuid.UUID, float]]] = [[] for _ in vectors]
    if not own or not vectors:
        return found

    async def run(statement: Any, keys: list[int]) -> None:
        for start in range(0, len(keys), _BATCH):
            part = keys[start : start + _BATCH]
            rows = await db.execute(
                statement.bindparams(bindparam("keys"), bindparam("vectors")),
                {
                    "keys": part,
                    "vectors": ["[" + ",".join(str(float(x)) for x in vectors[k]) + "]" for k in part],
                    "agent_id": agent_id,
                    "types": [str(t) for t in types],
                    "model": model,
                    "wanted": wanted,
                },
            )
            for k, memory_id, distance in rows:
                if distance is not None and not math.isnan(distance):
                    found[k].append((memory_id, 1 - float(distance)))

    missing = list(range(len(vectors)))
    if own > _BATCH_SCAN_LIMIT and index_pays_off(own, table, wanted):
        async with index_scan(db):
            await run(_INDEXED, missing)
        # The index gives up after a fixed number of rows. Never return less than a scan would.
        missing = [k for k in missing if len(found[k]) < min(wanted, own)]
        for k in missing:
            found[k] = []
    await run(_SCANNED, missing)
    return found
