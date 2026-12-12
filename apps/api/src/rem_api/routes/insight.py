"""Read models for dashboards: overview, timeline and graph."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from rem_api.deps import AgentDep, Db
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import GraphEdge, GraphNode, GraphOut, OverviewOut, VersionOut
from rem_engine.core.enums import ChangeType, MemoryState, MemoryType, ProposalStatus, RelationType
from rem_engine.core.errors import NotFoundError
from rem_engine.core.models import (
    ChangeProposal,
    Entity,
    Experience,
    Memory,
    MemoryEntity,
    MemoryRelationship,
    MemoryVersion,
    SleepCycle,
)
from rem_engine.sleep.jobs import ACTIVE

router = APIRouter()


@router.get("/overview", tags=["insight"])
async def overview(db: Db, agent: AgentDep) -> OverviewOut:
    async def count(query: Select[Any]) -> int:
        return int(await db.scalar(query) or 0)

    experiences = select(func.count()).where(Experience.agent_id == agent.id)
    groups = (
        await db.execute(
            select(Memory.type, Memory.state, func.count())
            .where(Memory.agent_id == agent.id)
            .group_by(Memory.type, Memory.state)
        )
    ).all()
    live = [(t, s, n) for t, s, n in groups if s is not MemoryState.ARCHIVED]
    day = func.date_trunc("day", Memory.created_at)
    daily = (
        await db.execute(
            select(day, Memory.type, func.count())
            .where(Memory.agent_id == agent.id)
            .group_by(day, Memory.type)
            .order_by(day)
        )
    ).all()
    totals = {t.value: 0 for t in MemoryType}
    growth: dict[str, dict[str, Any]] = {}
    for when, type_, n in daily:
        totals[type_] += n
        growth[when.date().isoformat()] = dict(totals)
    recent = await db.scalars(
        select(MemoryVersion)
        .where(
            MemoryVersion.agent_id == agent.id,
            MemoryVersion.cycle_id.is_not(None),
            MemoryVersion.change_type != ChangeType.ARCHIVED,  # clean-up, not learning
        )
        .order_by(MemoryVersion.created_at.desc(), MemoryVersion.id)
        .limit(12)
    )
    return OverviewOut(
        experiences=await count(experiences),
        pending_experiences=await count(
            experiences.where(Experience.consolidated_at.is_(None), Experience.suspicious.is_(False))
        ),
        active_memories=sum(n for _, _, n in live),
        archived_memories=sum(n for _, s, n in groups if s is MemoryState.ARCHIVED),
        consolidated_memories=sum(n for t, _, n in live if t is not MemoryType.EPISODIC),
        conflicted_memories=await count(
            select(func.count()).where(
                Memory.agent_id == agent.id,
                Memory.conflicted.is_(True),
                Memory.state != MemoryState.ARCHIVED,
            )
        ),
        pending_proposals=await count(
            select(func.count()).where(
                ChangeProposal.agent_id == agent.id, ChangeProposal.status == ProposalStatus.PENDING
            )
        ),
        active_cycles=await count(
            select(func.count()).where(SleepCycle.agent_id == agent.id, SleepCycle.status.in_(ACTIVE))
        ),
        by_type={t: sum(n for x, _, n in live if x is t) for t in MemoryType},
        by_state={s: sum(n for _, x, n in groups if x is s) for s in MemoryState},
        growth=[{"date": d, **v} for d, v in growth.items()],
        recent=[VersionOut.model_validate(v) for v in recent],
    )


@router.get("/timeline", tags=["insight"])
async def timeline(
    db: Db,
    agent: AgentDep,
    change_type: ChangeType | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[VersionOut]:
    """Every memory change, newest first."""
    query = select(MemoryVersion).where(MemoryVersion.agent_id == agent.id)
    if change_type:
        query = query.where(MemoryVersion.change_type == change_type)
    rows, following = await paginate(db, query, MemoryVersion.created_at, MemoryVersion.id, limit, cursor)
    return Page(items=[VersionOut.model_validate(v) for v in rows], next_cursor=following)


def _memory_node(m: Memory) -> GraphNode:
    return GraphNode(
        id=m.id,
        kind=m.type,
        label=m.content[:160],
        state=m.state,
        confidence=m.confidence,
        conflicted=m.conflicted,
        protected=m.protected,
    )


async def _edges(
    db: AsyncSession, agent_id: uuid.UUID, nodes: set[uuid.UUID], relations: list[RelationType] | None
) -> list[GraphEdge]:
    """Every edge whose two ends are among ``nodes``."""
    r = MemoryRelationship
    query = select(r).where(r.agent_id == agent_id, r.source_id.in_(nodes), r.target_id.in_(nodes))
    if relations:
        query = query.where(r.type.in_(relations))
    edges = [
        GraphEdge(
            source=x.source_id,
            target=x.target_id,
            type=x.type,
            weight=x.weight,
            is_hypothesis=x.is_hypothesis,
            basis=x.basis,
        )
        for x in await db.scalars(query)
    ]
    mentions = await db.scalars(
        select(MemoryEntity).where(
            MemoryEntity.agent_id == agent_id,
            MemoryEntity.memory_id.in_(nodes),
            MemoryEntity.entity_id.in_(nodes),
        )
    )
    return edges + [
        GraphEdge(source=x.memory_id, target=x.entity_id, type="mentions", weight=1) for x in mentions
    ]


@router.get("/graph", tags=["graph"])
async def read_graph(
    db: Db,
    agent: AgentDep,
    memory_type: Annotated[list[MemoryType] | None, Query()] = None,
    relation: Annotated[list[RelationType] | None, Query()] = None,
    include_entities: bool = True,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 150,
) -> GraphOut:
    """The most important memories with the links between them and the entities they share."""
    query = select(Memory).where(Memory.agent_id == agent.id)
    if memory_type:
        query = query.where(Memory.type.in_(memory_type))
    if not include_archived:
        query = query.where(Memory.state != MemoryState.ARCHIVED)
    knowledge_first = (Memory.type == MemoryType.EPISODIC).asc()
    rows = list(
        await db.scalars(
            query.order_by(
                knowledge_first, Memory.importance.desc(), Memory.updated_at.desc(), Memory.id
            ).limit(limit + 1)
        )
    )
    memories = rows[:limit]
    ids = {m.id for m in memories}
    entities: list[tuple[uuid.UUID, str]] = []
    if include_entities:
        found = (
            await db.execute(
                select(Entity.id, Entity.name)
                .join(MemoryEntity, MemoryEntity.entity_id == Entity.id)
                .where(MemoryEntity.memory_id.in_(ids), Entity.agent_id == agent.id)
                .group_by(Entity.id, Entity.name)
                .having(func.count() > 1)
                .order_by(func.count().desc(), Entity.name)
                .limit(60)
            )
        ).all()
        entities = [(i, name) for i, name in found]
    nodes = [_memory_node(m) for m in memories]
    nodes += [GraphNode(id=i, kind="entity", label=name) for i, name in entities]
    edges = await _edges(db, agent.id, {n.id for n in nodes}, relation)
    return GraphOut(nodes=nodes, edges=edges, truncated=len(rows) > limit)


@router.get("/graph/{node_id}", tags=["graph"])
async def read_neighbourhood(
    node_id: uuid.UUID,
    db: Db,
    agent: AgentDep,
    depth: Annotated[int, Query(ge=1, le=3)] = 1,
    limit: Annotated[int, Query(ge=1, le=300)] = 100,
) -> GraphOut:
    """Everything within ``depth`` hops of a memory or entity."""
    seen, frontier, truncated = {node_id}, {node_id}, False
    r, mentions = MemoryRelationship, MemoryEntity
    for _ in range(depth):
        links = await db.execute(
            select(r.source_id, r.target_id)
            .where(r.agent_id == agent.id, or_(r.source_id.in_(frontier), r.target_id.in_(frontier)))
            .union(
                select(mentions.memory_id, mentions.entity_id).where(
                    mentions.agent_id == agent.id,
                    or_(mentions.memory_id.in_(frontier), mentions.entity_id.in_(frontier)),
                )
            )
        )
        reached = sorted({i for pair in links for i in pair} - seen, key=str)
        truncated = truncated or len(seen) + len(reached) > limit
        frontier = set(reached[: max(0, limit - len(seen))])
        seen |= frontier
    memories = await db.scalars(select(Memory).where(Memory.id.in_(seen), Memory.agent_id == agent.id))
    entities = await db.scalars(select(Entity).where(Entity.id.in_(seen), Entity.agent_id == agent.id))
    nodes = [_memory_node(m) for m in memories]
    nodes += [GraphNode(id=x.id, kind="entity", label=x.name) for x in entities]
    if node_id not in {n.id for n in nodes}:
        raise NotFoundError("Graph node not found")
    return GraphOut(nodes=nodes, edges=await _edges(db, agent.id, seen, None), truncated=truncated)
