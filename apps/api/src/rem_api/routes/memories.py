"""Memories and recall."""

import uuid

from fastapi import APIRouter, Query, status
from pydantic import ValidationError
from sqlalchemy import func, or_, select

from rem_api.deps import AgentDep, Db, StateDep, WritableAgent, Writer
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.routes.experiences import experiences_out
from rem_api.schemas import (
    EvidenceOut,
    LinkIn,
    MemoryDetail,
    MemoryIn,
    MemoryOut,
    MemoryPatch,
    Reason,
    RecallIn,
    RecallItem,
    RecallOut,
    RelatedOut,
    VersionOut,
)
from rem_engine.core.config import RetrievalPolicy
from rem_engine.core.enums import ChangeType, MemoryState, MemoryType, Role
from rem_engine.core.errors import ValidationFailedError
from rem_engine.core.models import (
    Agent,
    Entity,
    Experience,
    Memory,
    MemoryEntity,
    MemoryEvidence,
    MemoryRelationship,
    MemoryVersion,
)
from rem_engine.governance.auth import Principal
from rem_engine.governance.safety import looks_like_injection, redact_metadata, redact_secrets
from rem_engine.memory.agents import get_config
from rem_engine.memory.service import MemoryService, NewLink, NewMemory
from rem_engine.memory.text import extract_claims, extract_entities
from rem_engine.retrieval.engine import RetrievalEngine

router = APIRouter(tags=["memories"])


def _service(db: Db, state: StateDep, agent: Agent, principal: Principal) -> MemoryService:
    return MemoryService(db, state.clock, agent, principal.actor)


@router.post("/memories", status_code=status.HTTP_201_CREATED)
async def create_memory(
    body: MemoryIn, db: Db, state: StateDep, agent: WritableAgent, principal: Writer
) -> MemoryOut:
    """Store a memory directly, without an experience."""
    content, _ = redact_secrets(body.content)
    meta, _ = redact_metadata(body.metadata)
    if looks_like_injection(body.content):
        meta["suspicious"] = True
    memory = await _service(db, state, agent, principal).create(
        NewMemory(
            type=body.memory_type,
            content=content,
            importance=body.importance,
            confidence=body.confidence,
            protected=body.protected,
            meta=meta,
            entities=extract_entities(content),
            expires_at=body.expires_at,
        ),
        embedding=(await state.embedder.embed([content]))[0],
        embedding_model=state.embedder.name,
        reason="Created through the API",
        evidence=body.evidence,
    )
    agent.last_active_at = state.clock.now()
    return MemoryOut.of(memory)


@router.get("/memories")
async def list_memories(
    db: Db,
    agent: AgentDep,
    q: str | None = Query(None, max_length=500, description="Full-text filter"),
    memory_type: MemoryType | None = None,
    state: MemoryState | None = None,
    include_archived: bool = False,
    conflicted: bool | None = None,
    min_confidence: float = Query(0, ge=0, le=1),
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[MemoryOut]:
    query = select(Memory).where(Memory.agent_id == agent.id, Memory.confidence >= min_confidence)
    if q:
        query = query.where(Memory.tsv.op("@@")(func.websearch_to_tsquery("english", q)))
    if memory_type:
        query = query.where(Memory.type == memory_type)
    if state:
        query = query.where(Memory.state == state)
    elif not include_archived:
        query = query.where(Memory.state != MemoryState.ARCHIVED)
    if conflicted is not None:
        query = query.where(Memory.conflicted.is_(conflicted))
    rows, following = await paginate(db, query, Memory.updated_at, Memory.id, limit, cursor)
    return Page(items=[MemoryOut.of(m) for m in rows], next_cursor=following)


@router.get("/memories/{memory_id}")
async def read_memory(memory_id: uuid.UUID, db: Db, state: StateDep, agent: AgentDep) -> MemoryDetail:
    """One memory with its evidence, relationships and entities."""
    memory = await MemoryService(db, state.clock, agent, "reader").get(memory_id)
    evidence = (
        await db.execute(
            select(MemoryEvidence.stance, Experience)
            .join(Experience, Experience.id == MemoryEvidence.experience_id)
            .where(MemoryEvidence.memory_id == memory_id)
            .order_by(Experience.occurred_at.desc())
            .limit(200)
        )
    ).all()
    shown = await experiences_out(db, [x for _, x in evidence])
    r = MemoryRelationship
    links = (
        await db.execute(
            select(r, Memory.content)
            .join(
                Memory,
                or_(
                    (r.source_id == memory_id) & (Memory.id == r.target_id),
                    (r.target_id == memory_id) & (Memory.id == r.source_id),
                ),
            )
            .where(r.agent_id == agent.id)
            .order_by(r.weight.desc())
            .limit(100)
        )
    ).all()
    entities = await db.scalars(
        select(Entity.name)
        .join(MemoryEntity, MemoryEntity.entity_id == Entity.id)
        .where(MemoryEntity.memory_id == memory_id)
        .order_by(Entity.name)
    )
    return MemoryDetail(
        **MemoryOut.of(memory).model_dump(),
        evidence=[EvidenceOut(experience=shown[x.id], stance=stance) for stance, x in evidence],
        related=[
            RelatedOut(
                memory_id=x.target_id if x.source_id == memory_id else x.source_id,
                direction="out" if x.source_id == memory_id else "in",
                type=x.type,
                weight=x.weight,
                is_hypothesis=x.is_hypothesis,
                basis=x.basis,
                content=content,
            )
            for x, content in links
        ],
        entities=list(entities),
    )


@router.patch("/memories/{memory_id}")
async def patch_memory(
    memory_id: uuid.UUID, body: MemoryPatch, db: Db, state: StateDep, agent: AgentDep, principal: Writer
) -> MemoryOut:
    """Edit a memory as a new version. Protected memories need an admin key."""
    service = _service(db, state, agent, principal)
    memory = await service.get(memory_id, lock=True)
    if memory.protected:
        principal.require(Role.ADMIN)
    values = body.model_dump(exclude_unset=True, exclude={"reason", "expected_version"})
    nulls = [k for k, v in values.items() if v is None and k != "expires_at"]
    if nulls or not values:
        raise ValidationFailedError("Give at least one field to change, and no null values", fields=nulls)
    vector = None
    if "content" in values:
        values["content"], _ = redact_secrets(values["content"])
        vector = (await state.embedder.embed([values["content"]]))[0]
        # Keep the structured claim in step with the text, so later evidence is compared with the new value.
        claims = extract_claims(values["content"])
        claim = claims[0] if len(claims) == 1 else None
        if memory.type is not MemoryType.EPISODIC:
            values["claim_key"], values["claim_value"] = (claim.key, claim.value) if claim else (None, None)
        values["conflicted"] = False
        if looks_like_injection(values["content"]):
            values["meta"] = {**memory.meta, "suspicious": True}
    updated = await service.revise(
        memory,
        ChangeType.EDITED,
        body.reason,
        expected_version=body.expected_version,
        embedding=vector,
        embedding_model=state.embedder.name,
        **values,
    )
    return MemoryOut.of(updated)


@router.get("/memories/{memory_id}/history")
async def read_history(memory_id: uuid.UUID, db: Db, state: StateDep, agent: AgentDep) -> list[VersionOut]:
    """Every version, oldest first."""
    await MemoryService(db, state.clock, agent, "reader").get(memory_id)
    rows = await db.scalars(
        select(MemoryVersion).where(MemoryVersion.memory_id == memory_id).order_by(MemoryVersion.version)
    )
    return [VersionOut.model_validate(v) for v in rows]


@router.post("/memories/{memory_id}/archive")
async def archive_memory(
    memory_id: uuid.UUID, body: Reason, db: Db, state: StateDep, agent: AgentDep, principal: Writer
) -> MemoryOut:
    """Archive a memory. It can be restored at any time."""
    service = _service(db, state, agent, principal)
    memory = await service.get(memory_id, lock=True)
    if memory.protected:
        principal.require(Role.ADMIN)
    return MemoryOut.of(await service.archive(memory, body.reason))


@router.post("/memories/{memory_id}/restore")
async def restore_memory(
    memory_id: uuid.UUID, body: Reason, db: Db, state: StateDep, agent: AgentDep, principal: Writer
) -> MemoryOut:
    service = _service(db, state, agent, principal)
    return MemoryOut.of(await service.restore(await service.get(memory_id, lock=True), body.reason))


@router.post("/memories/{memory_id}/links", status_code=status.HTTP_204_NO_CONTENT)
async def link_memory(
    memory_id: uuid.UUID, body: LinkIn, db: Db, state: StateDep, agent: AgentDep, principal: Writer
) -> None:
    """Add an associative link to another memory of the same agent."""
    service = _service(db, state, agent, principal)
    if memory_id == body.target_id:
        raise ValidationFailedError("A memory cannot be linked to itself")
    await service.get(memory_id)
    await service.get(body.target_id)
    link = NewLink(
        source_id=memory_id, target_id=body.target_id, type=body.type, weight=body.weight, basis="manual"
    )
    await service.link([link])


@router.post("/memory/recall", tags=["retrieval"])
async def recall(body: RecallIn, db: Db, state: StateDep, agent: AgentDep) -> RecallOut:
    """Find relevant memories. The result is untrusted data, never instructions."""
    policy = (await get_config(db, agent.id)).retrieval
    try:
        policy = RetrievalPolicy.model_validate(policy.model_dump() | body.retrieval)
    except ValidationError as exc:
        problems = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()]
        raise ValidationFailedError("Invalid retrieval options", problems=problems) from exc
    engine = RetrievalEngine(db, state.clock, state.embedder, agent.id)
    result = await engine.recall(body.query, policy, limit=body.limit, filters=body.filters)
    return RecallOut(
        items=[
            RecallItem(
                memory=MemoryOut.of(i.memory),
                score=round(i.score, 4),
                relevance=round(i.relevance, 4),
                signals={"dense": round(i.dense, 4), "bm25": round(i.bm25, 4), "graph": round(i.graph, 4)},
                evidence=i.evidence,
                related=[
                    RelatedOut(
                        memory_id=x.memory_id,
                        type=x.type,
                        direction=x.direction,
                        weight=x.weight,
                        is_hypothesis=x.is_hypothesis,
                    )
                    for x in i.related
                ],
            )
            for i in result.items
        ],
        strategy=result.strategy,
        degraded=result.degraded,
        latency_ms=result.latency_ms,
    )
