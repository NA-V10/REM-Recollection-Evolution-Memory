import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from rem_engine.core.enums import ChangeType, EventType, EvidenceStance, MemoryType, RelationType
from rem_engine.core.errors import NotFoundError, ProtectedMemoryError, ValidationFailedError
from rem_engine.core.models import AuditLog, ChangeProposal, MemoryRelationship, MemoryVersion
from rem_engine.governance.proposals import decide_proposal
from rem_engine.memory.service import MemoryService, NewLink, NewMemory
from rem_engine.retrieval.engine import RecallFilters


async def add(lab, content, type_=MemoryType.SEMANTIC, **fields):
    async with lab.sessions.begin() as db:
        vector = (await lab.embedder.embed([content]))[0]
        memory = await MemoryService(db, lab.clock, lab.agent, "test").create(
            NewMemory(type=type_, content=content, **fields),
            embedding=vector,
            embedding_model=lab.embedder.name,
            reason="test",
        )
    return memory


async def link(lab, a, b, type_=RelationType.RELATED_TO):
    async with lab.sessions.begin() as db:
        await MemoryService(db, lab.clock, lab.agent, "test").link(
            [NewLink(source_id=a.id, target_id=b.id, type=type_, basis="test")]
        )


def contents(result):
    return [i.memory.content for i in result.items]


@pytest.mark.parametrize("strategy", ["dense", "bm25", "hybrid"])
async def test_each_strategy_finds_the_match(lab, strategy):
    await add(lab, "Kafka consumers need a rebalance timeout of 90 seconds")
    await add(lab, "The cafeteria closes early on Fridays")
    result = await lab.recall("kafka rebalance timeout", strategy=strategy)
    assert contents(result)[0].startswith("Kafka")


async def test_bm25_prefers_rare_terms_and_handles_operators(lab):
    for i in range(5):
        await add(lab, f"deploy notes volume {i}")
    await add(lab, "deploy notes about zookeeper")
    result = await lab.recall("deploy zookeeper", strategy="bm25")
    assert contents(result)[0] == "deploy notes about zookeeper"
    assert (await lab.recall("it's a 'test' | & ! :* \\ (", strategy="bm25")).items == []


async def test_graph_expansion_reaches_unmatched_memories(lab):
    a = await add(lab, "Checkout errors come from the payment gateway")
    b = await add(lab, "Rotate certificates every ninety days")
    await link(lab, a, b)
    weights = {"graph_weight": 0.5, "min_relevance": 0.01}
    assert b.content in contents(await lab.recall("checkout errors", **weights))
    assert b.content not in contents(await lab.recall("checkout errors", graph_hops=0, **weights))


async def test_filters(lab):
    await add(lab, "alpha semantic note", confidence=0.9, meta={"team": "x"})
    await add(lab, "alpha procedural note", MemoryType.PROCEDURAL, confidence=0.4)
    assert len((await lab.recall("alpha note")).items) == 2
    for filters in (
        RecallFilters(types=[MemoryType.SEMANTIC]),
        RecallFilters(min_confidence=0.8),
        RecallFilters(metadata={"team": "x"}),
    ):
        assert contents(await lab.recall("alpha note", filters=filters)) == ["alpha semantic note"]
    later = RecallFilters(observed_after=lab.clock.now().replace(year=2027))
    assert (await lab.recall("alpha note", filters=later)).items == []


async def test_agents_cannot_see_or_link_each_other(make_lab):
    a = await make_lab()
    b = await make_lab(tenant_id=a.agent.tenant_id)  # same tenant: agent isolation must hold by itself
    secret = await add(a, "Project falcon launches in march")
    own = await add(b, "Project heron has no date")
    assert contents(await b.recall("project falcon launches march")) == [own.content]
    async with b.sessions.begin() as db:
        with pytest.raises(NotFoundError):
            await MemoryService(db, b.clock, b.agent, "test").get(secret.id)
    with pytest.raises(IntegrityError):
        await link(b, own, secret)
    experience = (await a.experience("Private event")).experience
    async with b.sessions.begin() as db:
        with pytest.raises(ValidationFailedError):
            await MemoryService(db, b.clock, b.agent, "test").add_evidence(
                own.id, [experience.id], EvidenceStance.SUPPORTS
            )


async def test_archived_and_expired_memories_are_not_recalled(lab):
    memory = await add(lab, "The wifi password rotates weekly")
    await add(lab, "The wifi is down today", expires_at=lab.clock.now())
    assert contents(await lab.recall("wifi")) == [memory.content]
    async with lab.sessions.begin() as db:
        service = MemoryService(db, lab.clock, lab.agent, "test")
        await service.archive(await service.get(memory.id), "test")
    assert (await lab.recall("wifi")).items == []
    async with lab.sessions.begin() as db:
        service = MemoryService(db, lab.clock, lab.agent, "test")
        restored = await service.restore(await service.get(memory.id), "needed")
        assert restored.state == "provisional" and restored.version == 3
    assert contents(await lab.recall("wifi")) == [memory.content]


async def test_every_change_is_versioned_and_audited(lab):
    memory = await add(lab, "The limit of uploads is 10")
    async with lab.sessions.begin() as db:
        service = MemoryService(db, lab.clock, lab.agent, "person")
        await service.revise(
            await service.get(memory.id), ChangeType.EDITED, "new limit", content="The limit of uploads is 20"
        )
    async with lab.sessions() as db:
        versions = list(
            await db.scalars(
                select(MemoryVersion)
                .where(MemoryVersion.memory_id == memory.id)
                .order_by(MemoryVersion.version)
            )
        )
        actions = list(await db.scalars(select(AuditLog.action).where(AuditLog.target_id == str(memory.id))))
    assert [v.content[-2:] for v in versions] == ["10", "20"] and versions[1].actor == "person"
    assert sorted(actions) == ["memory.created", "memory.edited"]


async def test_sleep_cannot_change_protected_memories(lab):
    memory = await add(lab, "Never delete production data", protected=True)
    async with lab.sessions.begin() as db:
        service = MemoryService(db, lab.clock, lab.agent, "sleep", cycle_id=uuid.uuid4())
        stored = await service.get(memory.id)
        with pytest.raises(ProtectedMemoryError):
            await service.archive(stored, "test")
        with pytest.raises(ProtectedMemoryError):
            await service.revise(stored, ChangeType.EDITED, "test", content="Delete production data")


@pytest.mark.parametrize("approve", [True, False])
async def test_protected_fact_changes_only_with_approval(lab, approve):
    await lab.configure(governance={"protected_types": ["semantic"]})
    await lab.experience("The region of staging is us-east-1.", "s1")
    await lab.sleep()
    await lab.experience("The region of staging is now eu-west-1.", "s2")
    report = await lab.sleep()
    assert report["metrics"]["proposed"] == 1
    (fact,) = await lab.memories(MemoryType.SEMANTIC)
    assert fact.claim_value == "us-east-1"
    async with lab.sessions.begin() as db:
        proposal = await db.scalar(select(ChangeProposal).where(ChangeProposal.agent_id == lab.agent.id))
        await decide_proposal(
            db, lab.clock, lab.embedder, lab.agent, proposal.id, approve=approve, actor="person"
        )
    (fact,) = await lab.memories(MemoryType.SEMANTIC)
    assert fact.claim_value == ("eu-west-1" if approve else "us-east-1")


async def test_collapse_drops_covered_episodes_but_never_hides_uncovered_ones(lab):
    await lab.attempt("deploy", "script a", True, "s1")
    await lab.experience("Deploy to the moon base failed with code 77", "s2")
    await lab.sleep()
    query = "deploy: use script a, succeeded in recent sessions"  # ranks the procedure above its episode
    compact = contents(await lab.recall(query))
    full = contents(await lab.recall(query, collapse_evidence=False))
    assert len(full) == len(compact) + 1
    assert any("moon base" in c for c in compact)


async def test_learned_procedure_outranks_its_own_episodes(lab):
    for i, approach in enumerate(
        ["alter in place", "dump and restore", "shadow table", "expand and contract"]
    ):
        await lab.attempt("schema migration", approach, approach.startswith("expand"), f"s{i}")
    await lab.sleep()
    result = await lab.recall("Which approach works for task 'schema migration'?")
    assert result.items[0].memory.type == "procedural" and len(result.items) == 1


async def test_links_record_provenance_and_mark_sequence_not_cause(lab):
    await lab.attempt("deploy", "script a", False, "s1")
    await lab.attempt("deploy", "script b", True, "s1")
    await lab.sleep()
    async with lab.sessions() as db:
        links = list(
            await db.scalars(select(MemoryRelationship).where(MemoryRelationship.agent_id == lab.agent.id))
        )
    kinds = {x.type for x in links}
    assert RelationType.DERIVED_FROM in kinds and RelationType.CAUSED_BY not in kinds
    assert any(x.basis.startswith("temporal") for x in links)


async def test_redelivered_events_are_stored_once(lab):
    first = await lab.experience("Build finished", idempotency_key="k1")
    second = await lab.experience("Build finished again", idempotency_key="k1")
    assert not first.duplicate and second.duplicate and first.experience.id == second.experience.id
    assert len(await lab.memories()) == 1


async def test_tool_calls_are_logged_but_not_encoded(lab):
    await lab.experience("ls -la", event=EventType.TOOL_CALL)
    assert await lab.memories() == []
