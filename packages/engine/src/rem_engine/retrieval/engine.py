"""Hybrid retrieval over the memories of one agent."""

import math
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Float, Numeric, Select, and_, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import RetrievalPolicy
from rem_engine.core.enums import EvidenceStance, MemoryState, MemoryType, RelationType, RetrievalStrategy
from rem_engine.core.errors import ProviderError
from rem_engine.core.models import Entity, Memory, MemoryEntity, MemoryEvidence, MemoryRelationship
from rem_engine.core.telemetry import RECALL_SECONDS
from rem_engine.memory.providers import Embedder
from rem_engine.memory.text import content_words, extract_entities
from rem_engine.memory.vectors import TABLE_SIZE, index_pays_off, index_scan

_BM25_K1 = 1.2
_BM25_B = 0.75
_GRAPH_SEEDS = 5
_HOP_DECAY = 0.5


class RecallFilters(BaseModel):
    types: list[MemoryType] | None = None
    states: list[MemoryState] | None = Field(None, description="Defaults to every state except archived")
    min_confidence: float = Field(0, ge=0, le=1)
    observed_after: datetime | None = None
    observed_before: datetime | None = None
    metadata: dict[str, Any] | None = Field(None, description="JSON containment match")
    include_suspicious: bool = False


@dataclass
class Scored:
    memory: Memory
    dense: float = 0.0
    bm25: float = 0.0
    graph: float = 0.0
    relevance: float = 0.0
    score: float = 0.0
    evidence: list[uuid.UUID] = field(default_factory=list)
    related: list["Related"] = field(default_factory=list)


@dataclass(frozen=True)
class Related:
    memory_id: uuid.UUID
    type: RelationType
    direction: str
    weight: float
    is_hypothesis: bool


@dataclass
class RecallResult:
    items: list[Scored]
    strategy: RetrievalStrategy
    degraded: bool
    latency_ms: float


@dataclass(frozen=True)
class Corpus:
    terms: list[str]
    active: int
    average_length: float
    searchable: int  # memories of the requested states and types
    table: float


class RetrievalEngine:
    def __init__(self, db: AsyncSession, clock: Clock, embedder: Embedder, agent_id: uuid.UUID) -> None:
        self.db, self.clock, self.embedder, self.agent_id = db, clock, embedder, agent_id

    async def recall(
        self,
        query: str,
        policy: RetrievalPolicy,
        *,
        limit: int = 5,
        filters: RecallFilters | None = None,
        record_access: bool = True,
    ) -> RecallResult:
        started = time.perf_counter()
        filters = filters or RecallFilters()
        found: dict[uuid.UUID, Scored] = {}
        strategy, degraded = policy.strategy, False

        corpus = await self._inspect(query, filters)
        if strategy is not RetrievalStrategy.BM25:
            try:
                await self._dense(query, policy, filters, found, corpus)
            except ProviderError:
                # Keyword search still works without the embedding provider. The caller is told.
                strategy, degraded = RetrievalStrategy.BM25, True
        if strategy is not RetrievalStrategy.DENSE:
            await self._bm25(policy, filters, found, corpus)
            if policy.query_expansion == "feedback" and found:
                more = await self._inspect(self._expand(query, found), filters)
                await self._bm25(policy, filters, found, more, weight=0.5)
        if strategy is RetrievalStrategy.HYBRID and policy.graph_hops and policy.graph_weight:
            await self._graph(query, policy, filters, found)

        ranked = self._rank(list(found.values()), policy, strategy)
        await self._attach_evidence(ranked)
        if policy.collapse_evidence:
            ranked = _collapse(_lift(ranked))
        items = ranked[:limit]
        if policy.reranker == "mmr" and len(ranked) > 1:
            pool = ranked[: max(20, 4 * limit)]
            items = _mmr(pool, await self._vectors(pool), limit, policy.mmr_lambda)
        await self._attach_related(items)
        if record_access and items:
            await self.db.execute(
                update(Memory)
                .where(Memory.id.in_([i.memory.id for i in items]), Memory.agent_id == self.agent_id)
                .values(access_count=Memory.access_count + 1, last_accessed_at=self.clock.now())
                .execution_options(synchronize_session=False)
            )
        elapsed = time.perf_counter() - started
        RECALL_SECONDS.labels(strategy).observe(elapsed)
        return RecallResult(items, strategy, degraded, round(elapsed * 1000, 2))

    def _filtered[T: Select[Any]](self, query: T, f: RecallFilters) -> T:
        query = query.where(Memory.agent_id == self.agent_id, Memory.confidence >= f.min_confidence)
        query = query.where(or_(Memory.expires_at.is_(None), Memory.expires_at > self.clock.now()))
        query = query.where(Memory.state.in_(f.states) if f.states else Memory.state != MemoryState.ARCHIVED)
        if f.types:
            query = query.where(Memory.type.in_(f.types))
        if f.observed_after:
            query = query.where(Memory.observed_at >= f.observed_after)
        if f.observed_before:
            query = query.where(Memory.observed_at <= f.observed_before)
        if f.metadata:
            query = query.where(Memory.meta.contains(f.metadata))
        if not f.include_suspicious:
            query = query.where(~Memory.meta.contains({"suspicious": True}))
        return query

    async def _inspect(self, query: str, f: RecallFilters) -> "Corpus":
        """Search terms of the query, and the statistics that ranking and the choice of index need."""
        active = Memory.state != MemoryState.ARCHIVED
        wanted = Memory.state.in_(f.states) if f.states else active
        if f.types:
            wanted = and_(wanted, Memory.type.in_(f.types))
        row = (
            await self.db.execute(
                select(
                    func.tsvector_to_array(func.to_tsvector("english", query)),
                    func.count().filter(active),
                    func.avg(Memory.token_count).filter(active),
                    func.count().filter(wanted),
                    TABLE_SIZE,
                ).where(Memory.agent_id == self.agent_id)
            )
        ).one()
        return Corpus(list(row[0] or []), int(row[1]), float(row[2] or 1), int(row[3]), float(row[4]))

    async def _dense(
        self,
        query: str,
        policy: RetrievalPolicy,
        f: RecallFilters,
        found: dict[uuid.UUID, Scored],
        corpus: "Corpus",
    ) -> None:
        vector = (await self.embedder.embed([query]))[0]
        distance = Memory.embedding.cosine_distance(vector).label("distance")
        nearest = (
            self._filtered(
                select(Memory, distance).where(
                    Memory.embedding.is_not(None), Memory.embedding_model == self.embedder.name
                ),
                f,
            )
            .order_by(distance)
            .limit(policy.candidates)
        )
        rows: Sequence[Any] = []
        if index_pays_off(corpus.searchable, corpus.table, policy.candidates):
            async with index_scan(self.db):
                rows = (await self.db.execute(nearest)).all()
        if len(rows) < policy.candidates:  # few rows pass the filters, so the index may have given up
            rows = (await self.db.execute(nearest)).all()
        for memory, value in rows:
            found.setdefault(memory.id, Scored(memory)).dense = max(0.0, 1.0 - float(value))

    async def _bm25(
        self,
        policy: RetrievalPolicy,
        f: RecallFilters,
        found: dict[uuid.UUID, Scored],
        corpus: "Corpus",
        weight: float = 1.0,
    ) -> None:
        """Okapi BM25 over the agent's active memories, from tsvector positions."""
        terms = corpus.terms
        if not terms:
            return
        words = func.unnest(Memory.tsv).table_valued("lexeme", "positions", "weights", joins_implicitly=True)
        any_term = " | ".join("'" + t.replace("\\", "\\\\").replace("'", "''") + "'" for t in terms)
        hit = self._filtered(
            select(
                Memory.id,
                Memory.observed_at,
                words.c.lexeme,
                func.coalesce(func.cardinality(words.c.positions), 1).label("tf"),
                Memory.token_count.label("length"),
            ).where(Memory.tsv.op("@@")(cast(any_term, TSQUERY)), words.c.lexeme.in_(terms)),
            f,
        ).cte("hit")
        term = select(hit.c.lexeme, cast(func.count(), Float).label("n")).group_by(hit.c.lexeme).cte("term")
        idf = func.ln(1 + (func.greatest(corpus.active, term.c.n) - term.c.n + 0.5) / (term.c.n + 0.5))
        norm = hit.c.tf + _BM25_K1 * (1 - _BM25_B + _BM25_B * hit.c.length / corpus.average_length)
        score = func.round(cast(func.sum(idf * hit.c.tf * (_BM25_K1 + 1) / norm), Numeric), 9)
        rows = await self.db.execute(
            select(hit.c.id, score)
            .join(term, term.c.lexeme == hit.c.lexeme)
            .group_by(hit.c.id, hit.c.observed_at)
            .order_by(score.desc(), hit.c.observed_at.desc(), hit.c.id)
            .limit(policy.candidates)
        )
        best = [(i, float(value)) for i, value in rows]
        if not best:
            return
        await self._load([i for i, _ in best], found)
        for memory_id, value in best:
            found[memory_id].bm25 = max(found[memory_id].bm25, weight * value / best[0][1])

    async def _graph(
        self, query: str, policy: RetrievalPolicy, f: RecallFilters, found: dict[uuid.UUID, Scored]
    ) -> None:
        """Spread activation from the best seeds over typed links and shared entities."""
        seeds = self._rank(list(found.values()), policy, RetrievalStrategy.HYBRID)[:_GRAPH_SEEDS]
        activation = {s.memory.id: s.relevance for s in seeds}
        names = extract_entities(query)
        if names:
            rows = await self.db.scalars(
                select(MemoryEntity.memory_id)
                .join(Entity, Entity.id == MemoryEntity.entity_id)
                .where(Entity.agent_id == self.agent_id, Entity.name.in_(names))
                .limit(policy.candidates)
            )
            for memory_id in rows:
                activation.setdefault(memory_id, _HOP_DECAY)
        reached = dict(activation)
        frontier = activation
        for _ in range(policy.graph_hops):
            if not frontier:
                break
            links = await self.db.execute(
                select(MemoryRelationship.source_id, MemoryRelationship.target_id, MemoryRelationship.weight)
                .where(
                    MemoryRelationship.agent_id == self.agent_id,
                    or_(
                        MemoryRelationship.source_id.in_(frontier), MemoryRelationship.target_id.in_(frontier)
                    ),
                )
                .order_by(MemoryRelationship.weight.desc())
                .limit(policy.candidates * 4)
            )
            following: dict[uuid.UUID, float] = {}
            for source, target, weight in links:
                for a, b in ((source, target), (target, source)):
                    if a in frontier and b not in reached:
                        following[b] = max(following.get(b, 0), frontier[a] * weight * _HOP_DECAY)
            reached |= following
            frontier = following
        missing = [i for i in reached if i not in found]
        if missing:
            allowed = await self.db.scalars(self._filtered(select(Memory).where(Memory.id.in_(missing)), f))
            for memory in allowed:
                found[memory.id] = Scored(memory)
        for memory_id, value in reached.items():
            if memory_id in found:
                found[memory_id].graph = min(1.0, value)

    async def _load(self, ids: list[uuid.UUID], found: dict[uuid.UUID, Scored]) -> None:
        missing = [i for i in ids if i not in found]
        if missing:
            for memory in await self.db.scalars(select(Memory).where(Memory.id.in_(missing))):
                found[memory.id] = Scored(memory)

    @staticmethod
    def _expand(query: str, found: dict[uuid.UUID, Scored]) -> str:
        """Pseudo-relevance feedback: add the commonest new terms of the best three matches."""
        top = sorted(found.values(), key=lambda s: -(s.dense + s.bm25))[:3]
        known = set(content_words(query))
        terms = Counter(w for s in top for w in set(content_words(s.memory.content)) - known)
        return " ".join([w for w, _ in sorted(terms.items(), key=lambda kv: (-kv[1], kv[0]))[:5]])

    def _rank(
        self, items: list[Scored], policy: RetrievalPolicy, strategy: RetrievalStrategy
    ) -> list[Scored]:
        weights = {
            RetrievalStrategy.DENSE: (1.0, 0.0, 0.0),
            RetrievalStrategy.BM25: (0.0, 1.0, 0.0),
            RetrievalStrategy.HYBRID: (policy.dense_weight, policy.bm25_weight, policy.graph_weight),
        }[strategy]
        scale = sum(weights) or 1.0
        now = self.clock.now()
        for s in items:
            s.relevance = (weights[0] * s.dense + weights[1] * s.bm25 + weights[2] * s.graph) / scale
            age = max(0.0, (now - s.memory.observed_at).total_seconds() / 3600)
            recency = 0.5 ** (age / policy.recency_half_life_hours)
            s.score = s.relevance
            for alpha, prior in (
                (policy.recency_alpha, recency),
                (policy.importance_alpha, s.memory.importance),
                (policy.confidence_alpha, s.memory.confidence),
            ):
                s.score *= 1 - alpha + alpha * prior
        kept = [s for s in items if s.relevance >= policy.min_relevance]
        return sorted(
            kept, key=lambda s: (-round(s.score, 9), -s.memory.observed_at.timestamp(), s.memory.content)
        )

    async def _vectors(self, items: list[Scored]) -> dict[uuid.UUID, list[float]]:
        rows = await self.db.execute(
            select(Memory.id, Memory.embedding).where(
                Memory.id.in_([s.memory.id for s in items]), Memory.embedding_model == self.embedder.name
            )
        )
        return {i: [float(x) for x in vector] for i, vector in rows if vector is not None}

    async def _attach_evidence(self, items: list[Scored]) -> None:
        by_id = {s.memory.id: s for s in items}
        rows = await self.db.execute(
            select(MemoryEvidence.memory_id, MemoryEvidence.experience_id).where(
                MemoryEvidence.memory_id.in_(by_id), MemoryEvidence.stance == EvidenceStance.SUPPORTS
            )
        )
        for memory_id, experience_id in rows:
            by_id[memory_id].evidence.append(experience_id)

    async def _attach_related(self, items: list[Scored]) -> None:
        by_id = {s.memory.id: s for s in items}
        r = MemoryRelationship
        rows = await self.db.scalars(
            select(r)
            .where(and_(r.agent_id == self.agent_id, or_(r.source_id.in_(by_id), r.target_id.in_(by_id))))
            .order_by(r.weight.desc())
        )
        for link in rows:
            for own, other, direction in (
                (link.source_id, link.target_id, "out"),
                (link.target_id, link.source_id, "in"),
            ):
                if own in by_id and len(by_id[own].related) < 10:
                    by_id[own].related.append(
                        Related(other, link.type, direction, link.weight, link.is_hypothesis)
                    )


def _lift(ranked: list[Scored]) -> list[Scored]:
    """Rank derived knowledge at least as high as the episodes it was derived from.

    A summary is longer than each episode behind it, so length normalisation would otherwise bury it.
    """
    best: dict[uuid.UUID, float] = {}
    for s in ranked:
        if s.memory.type is MemoryType.EPISODIC:
            for experience_id in s.evidence:
                best[experience_id] = max(best.get(experience_id, 0.0), s.score)
    for s in ranked:
        if s.memory.type is not MemoryType.EPISODIC and not (s.memory.conflicted or s.memory.is_hypothesis):
            s.score = max([s.score, *(best.get(e, 0.0) for e in s.evidence)])
    return sorted(ranked, key=lambda s: (-round(s.score, 9), s.memory.type is MemoryType.EPISODIC))


def _collapse(ranked: list[Scored]) -> list[Scored]:
    """Drop an episode when a fact or procedure derived from all of its evidence already ranks above it.

    Only knowledge about one subject may stand in for its evidence. Free text may summarise several things,
    and a summary loses detail.
    """
    covered: set[uuid.UUID] = set()
    kept = []
    for s in ranked:
        if s.memory.type is MemoryType.EPISODIC:
            if s.evidence and covered.issuperset(s.evidence):
                continue
        elif s.memory.claim_key and not (s.memory.conflicted or s.memory.is_hypothesis):
            covered.update(s.evidence)
        kept.append(s)
    return kept


def _mmr(
    ranked: list[Scored], vectors: dict[uuid.UUID, list[float]], limit: int, trade_off: float
) -> list[Scored]:
    """Maximal marginal relevance: prefer results that add something new."""
    pool = list(ranked)
    chosen: list[Scored] = []
    overlap = dict.fromkeys((s.memory.id for s in pool), 0.0)
    while pool and len(chosen) < limit:
        best = max(pool, key=lambda s: trade_off * s.score - (1 - trade_off) * s.score * overlap[s.memory.id])
        pool.remove(best)
        chosen.append(best)
        picked = vectors.get(best.memory.id)
        for s in pool:
            other = vectors.get(s.memory.id)
            if picked and other:
                overlap[s.memory.id] = max(overlap[s.memory.id], math.sumprod(picked, other))
    return chosen
