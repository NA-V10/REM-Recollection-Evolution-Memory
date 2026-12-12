"""Shared state of one sleep cycle, and the read queries its stages need."""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import AgentConfig
from rem_engine.core.enums import EvidenceStance, MemoryState, MemoryType
from rem_engine.core.models import Agent, Experience, Memory, MemoryEvidence
from rem_engine.memory.providers import Embedder
from rem_engine.sleep.belief import Belief
from rem_engine.sleep.plan import EvidenceRef, SleepPlan
from rem_engine.sleep.reflection import Lesson, ReflectionResult, Reflector


@dataclass(frozen=True)
class Neighbour:
    memory_id: uuid.UUID
    similarity: float


@dataclass
class Conflict:
    """A claim whose value disagrees with what is already believed."""

    belief_ids: list[uuid.UUID]
    lesson: Lesson
    refs: list[EvidenceRef]


@dataclass
class TaskPattern:
    """Observed outcomes of each approach to one kind of task. Counts are sessions, not events."""

    task: str
    successes: dict[str, list[EvidenceRef]] = field(default_factory=dict)
    failures: dict[str, list[EvidenceRef]] = field(default_factory=dict)

    def approaches(self) -> set[str]:
        return set(self.successes) | set(self.failures)

    def tally(self, approach: str) -> tuple[int, int]:
        won = {r.session_id for r in self.successes.get(approach, [])}
        lost = {r.session_id for r in self.failures.get(approach, [])}
        return len(won), len(lost)


@dataclass
class CycleContext:
    db: AsyncSession
    clock: Clock
    agent: Agent
    config: AgentConfig
    embedder: Embedder
    reflector: Reflector
    cycle_id: uuid.UUID
    checkpoint: dict[str, Any] | None = None

    plan: SleepPlan = field(default_factory=SleepPlan)
    experiences: list[Experience] = field(default_factory=list)
    selection_scores: dict[uuid.UUID, float] = field(default_factory=dict)
    patterns: list[TaskPattern] = field(default_factory=list)
    reflection: ReflectionResult = field(default_factory=ReflectionResult)
    beliefs: dict[uuid.UUID, Belief] = field(default_factory=dict)
    conflicts: list[Conflict] = field(default_factory=list)
    episodes: dict[uuid.UUID, Memory] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def now(self) -> datetime:
        return self.clock.now()

    def ref(self, x: Experience) -> EvidenceRef:
        return EvidenceRef(experience_id=x.id, session_id=x.session_id, occurred_at=x.occurred_at)

    def refs(self, ids: Iterable[uuid.UUID]) -> list[EvidenceRef]:
        wanted = set(ids)
        return [self.ref(x) for x in self.experiences if x.id in wanted]

    def active_beliefs(self, key: str) -> list[Belief]:
        found = [b for b in self.beliefs.values() if b.claim_key == key and b.superseded_by is None]
        # The first is the incumbent: observed before hypothetical, then whichever was believed earlier.
        return sorted(found, key=lambda b: (b.is_hypothesis, b.seq, b.created_at, b.observed_at))

    async def load_beliefs(
        self, *, keys: Iterable[str] = (), ids: Iterable[uuid.UUID] = (), immature: bool = False
    ) -> None:
        """Load derived memories with their evidence into the working set."""
        wanted = (
            Memory.state.in_([MemoryState.PROVISIONAL, MemoryState.DEVELOPING])
            if immature
            else or_(Memory.claim_key.in_(list(keys)), Memory.id.in_(list(ids)))
        )
        query = select(Memory).where(
            Memory.agent_id == self.agent.id,
            Memory.type != MemoryType.EPISODIC,
            Memory.state != MemoryState.ARCHIVED,
            wanted,
        )
        rows = (await self.db.scalars(query.order_by(Memory.updated_at.desc()).limit(1000))).all()
        fresh = [m for m in rows if m.id not in self.beliefs]
        evidence: dict[uuid.UUID, list[tuple[EvidenceRef, EvidenceStance]]] = {m.id: [] for m in fresh}
        for link, x in await self.db.execute(
            select(MemoryEvidence, Experience)
            .join(Experience, Experience.id == MemoryEvidence.experience_id)
            .where(MemoryEvidence.memory_id.in_(evidence))
        ):
            evidence[link.memory_id].append((self.ref(x), link.stance))
        for m in fresh:
            self.beliefs[m.id] = Belief.from_memory(m, evidence[m.id])

    async def episodes_for(self, experience_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[Memory]]:
        """Active episodic memories by the experience that supports them."""
        result: dict[uuid.UUID, list[Memory]] = {}
        rows = await self.db.execute(
            select(MemoryEvidence.experience_id, Memory)
            .join(Memory, Memory.id == MemoryEvidence.memory_id)
            .where(
                MemoryEvidence.experience_id.in_(list(experience_ids)),
                Memory.agent_id == self.agent.id,
                Memory.type == MemoryType.EPISODIC,
                Memory.state != MemoryState.ARCHIVED,
            )
        )
        for experience_id, memory in rows:
            result.setdefault(experience_id, []).append(memory)
            self.episodes[memory.id] = memory
        return result

    async def neighbours(
        self, vector: list[float], types: list[MemoryType], limit: int, exclude: uuid.UUID | None = None
    ) -> list[Neighbour]:
        """Nearest active memories of this agent that share the current embedding model."""
        await self.db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        distance = Memory.embedding.cosine_distance(vector)
        query = (
            select(Memory.id, distance)
            .where(
                Memory.agent_id == self.agent.id,
                Memory.type.in_(types),
                Memory.state != MemoryState.ARCHIVED,
                Memory.embedding.is_not(None),
                Memory.embedding_model == self.embedder.name,
            )
            .order_by(distance)
            .limit(limit + 1)
        )
        rows = (await self.db.execute(query)).all()
        return [Neighbour(i, 1 - float(d)) for i, d in rows if i != exclude][:limit]
