"""Agents large enough to use the vector index, and batched writes."""

import asyncio
import random

import pytest
from sqlalchemy import func, select, text

from rem_engine.core.enums import EventType, MemoryType
from rem_engine.core.models import AuditLog, Memory, MemoryEntity, MemoryVersion
from rem_engine.memory import vectors
from rem_engine.memory.collector import ExperienceIn
from rem_engine.retrieval.engine import RecallFilters

SIZE = 1200


def item(content: str, session: str = "s1", **fields) -> ExperienceIn:
    return ExperienceIn(session_id=session, event_type=EventType.OBSERVATION, content=content, **fields)


def facts(n: int, seed: int = 0) -> list[ExperienceIn]:
    rng = random.Random(seed)
    return [item(f"The port of service-{i} is {rng.randrange(10**6)}.", f"s{i // 100}") for i in range(n)]


@pytest.fixture
async def big(lab):
    await lab.configure(sleep={"enabled": False})  # the scheduler looks at every agent, also in later tests
    for start in range(0, SIZE, 400):
        await lab.ingest(facts(SIZE)[start : start + 400])
    async with lab.sessions.begin() as db:
        await db.execute(text("ANALYZE memories"))
    return lab


def test_the_index_is_for_large_agents_that_own_much_of_the_table():
    assert not vectors.index_pays_off(1_900, 1_900, 50)
    assert vectors.index_pays_off(10_000, 10_000, 50)
    assert not vectors.index_pays_off(5_000, 1_000_000, 50)


async def test_index_and_scan_agree(big, make_lab, monkeypatch):
    other = await make_lab()
    await other.configure(sleep={"enabled": False})
    await other.ingest(facts(300))  # the same texts in another agent must never come back
    questions = await big.embedder.embed([f"What is the port of service-{i}?" for i in range(0, 1200, 60)])

    async def search():
        async with big.sessions.begin() as db:
            found = await vectors.nearest(
                db,
                big.agent.id,
                questions,
                types=[MemoryType.EPISODIC],
                model=big.embedder.name,
                wanted=5,
                own=SIZE,
                table=SIZE + 300,
            )
            assert await db.scalar(text("SHOW enable_sort")) == "on"
        return found

    scanned = await search()
    monkeypatch.setattr(vectors, "_BATCH_SCAN_LIMIT", 0)
    monkeypatch.setattr(vectors, "_MIN_INDEXED", SIZE)
    indexed = await search()
    for a, b in zip(scanned, indexed, strict=True):
        assert len(a) == len(b) == 5
    total = [sum(s for near in found for _, s in near) for found in (scanned, indexed)]
    assert total[1] == pytest.approx(total[0], rel=0.03)  # the index is approximate
    ids = {i for near in indexed for i, _ in near}
    async with big.sessions() as db:
        assert set(await db.scalars(select(Memory.agent_id).where(Memory.id.in_(ids)))) == {big.agent.id}


async def test_recall_through_the_index_finds_rare_matches(big, monkeypatch):
    monkeypatch.setattr("rem_engine.retrieval.engine.index_pays_off", lambda *_: True)
    rare = "The port of service-7 was chosen by Dana."
    await big.experience(rare, event=EventType.FEEDBACK)
    top = (await big.recall("What is the port of service-7?")).items
    assert all("service-7 " in i.memory.content for i in top[:2])
    filtered = (await big.recall("port", filters=RecallFilters(metadata={"event_type": "feedback"}))).items
    assert [i.memory.content for i in filtered] == [rare]


async def test_a_batch_writes_the_same_records_as_single_calls(lab):
    batch = [item("Ask Dana about `deploy.sh`.", "a"), item("Ask Dana about backups.", "b")]
    results = await lab.ingest([*batch, batch[0]])
    assert [r.duplicate for r in results] == [False, False, True]
    assert results[0].experience.id == results[2].experience.id
    assert results[0].experience.session_id != results[1].experience.session_id
    assert [r.duplicate for r in await lab.ingest(batch)] == [True, True]
    async with lab.sessions() as db:
        for table in (Memory, MemoryVersion):
            count = select(func.count()).select_from(table).where(table.agent_id == lab.agent.id)
            assert await db.scalar(count) == 2
        created = select(func.count()).where(
            AuditLog.agent_id == lab.agent.id, AuditLog.action == "memory.created"
        )
        assert await db.scalar(created) == 2
        linked = select(func.count(MemoryEntity.memory_id.distinct())).where(
            MemoryEntity.agent_id == lab.agent.id
        )
        assert await db.scalar(linked) == 2


async def test_concurrent_batches_with_the_same_events_do_not_deadlock(lab):
    await lab.configure(sleep={"enabled": False})
    events = facts(100)
    results = await asyncio.gather(lab.ingest(events), lab.ingest(events[::-1]))
    assert sum(not r.duplicate for batch in results for r in batch) == 100
