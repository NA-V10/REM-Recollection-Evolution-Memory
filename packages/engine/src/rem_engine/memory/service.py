"""The only module that mutates memories. Each change writes a version row and an audit row."""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.enums import ChangeType, EvidenceStance, MemoryState, MemoryType, RelationType
from rem_engine.core.errors import ConflictError, NotFoundError, ProtectedMemoryError, ValidationFailedError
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
from rem_engine.core.telemetry import MUTATIONS
from rem_engine.governance.audit import record_audit
from rem_engine.memory.text import count_tokens


class NewMemory(BaseModel):
    type: MemoryType
    content: str = Field(min_length=1)
    claim_key: str | None = None
    claim_value: str | None = None
    confidence: float = Field(0.5, ge=0, le=1)
    importance: float = Field(0.5, ge=0, le=1)
    state: MemoryState = MemoryState.PROVISIONAL
    protected: bool = False
    conflicted: bool = False
    is_hypothesis: bool = False
    source: str = "api"
    meta: dict[str, Any] = {}
    entities: list[str] = []
    observed_at: datetime | None = None
    expires_at: datetime | None = None


class NewLink(BaseModel):
    source_id: uuid.UUID
    target_id: uuid.UUID
    type: RelationType
    weight: float = Field(1.0, ge=0, le=1)
    basis: str
    is_hypothesis: bool = False

    @model_validator(mode="after")
    def _distinct(self) -> "NewLink":
        if self.source_id == self.target_id:
            raise ValueError("a memory cannot be linked to itself")
        return self


@dataclass(frozen=True)
class Creation:
    """One memory to create, and why."""

    memory: NewMemory
    reason: str
    embedding: list[float] | None = None
    evidence: list[uuid.UUID] = field(default_factory=list)
    memory_id: uuid.UUID = field(default_factory=uuid.uuid4)


class MemoryService:
    """Memory mutations for one agent, inside the caller's transaction.

    ``cycle_id`` marks changes made by the sleep engine. Those may never alter or archive protected memories.
    """

    def __init__(
        self, db: AsyncSession, clock: Clock, agent: Agent, actor: str, cycle_id: uuid.UUID | None = None
    ) -> None:
        self.db, self.clock, self.agent, self.actor, self.cycle_id = db, clock, agent, actor, cycle_id

    async def get(self, memory_id: uuid.UUID, *, lock: bool = False) -> Memory:
        query = select(Memory).where(Memory.id == memory_id, Memory.agent_id == self.agent.id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        memory = await self.db.scalar(query)
        if memory is None:
            raise NotFoundError("Memory not found", memory_id=str(memory_id))
        return memory

    async def lock(self, memory_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Memory]:
        """Lock memories in one fixed order, so that two writers cannot deadlock."""
        rows = await self.db.scalars(
            select(Memory)
            .where(Memory.id.in_(set(memory_ids)), Memory.agent_id == self.agent.id)
            .order_by(Memory.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return {m.id: m for m in rows}

    async def create(
        self,
        new: NewMemory,
        *,
        embedding: list[float] | None,
        embedding_model: str | None,
        reason: str,
        evidence: Iterable[uuid.UUID] = (),
        memory_id: uuid.UUID | None = None,
    ) -> Memory:
        creation = Creation(new, reason, embedding, list(evidence), memory_id or uuid.uuid4())
        return (await self.create_many([creation], embedding_model))[0]

    async def create_many(self, items: Sequence[Creation], embedding_model: str | None) -> list[Memory]:
        """Create memories with their evidence, entities, first version and audit row."""
        now = self.clock.now()
        memories = [
            Memory(
                id=item.memory_id,
                agent_id=self.agent.id,
                **item.memory.model_dump(exclude={"entities", "observed_at"}),
                version=1,
                embedding=item.embedding,
                embedding_model=embedding_model if item.embedding else None,
                token_count=count_tokens(item.memory.content),
                observed_at=item.memory.observed_at or now,
                created_at=now,
                updated_at=now,
            )
            for item in items
        ]
        self.db.add_all(memories)
        await self.db.flush()
        await self.add_evidence_many([(i.memory_id, i.evidence, EvidenceStance.SUPPORTS) for i in items])
        await self._set_entities({i.memory_id: i.memory.entities for i in items})
        for memory, item in zip(memories, items, strict=True):
            self._record(memory, ChangeType.CREATED, item.reason)
        return memories

    async def revise(
        self,
        memory: Memory,
        change: ChangeType,
        reason: str,
        *,
        expected_version: int | None = None,
        embedding: list[float] | None = None,
        embedding_model: str | None = None,
        **values: Any,
    ) -> Memory:
        """Apply new values as the next version. Earlier versions stay in ``memory_versions``."""
        if expected_version is not None and memory.version != expected_version:
            raise ConflictError(
                "Memory was changed by someone else", expected=expected_version, actual=memory.version
            )
        rewrites = "content" in values and values["content"] != memory.content
        if memory.protected and self.cycle_id and (rewrites or change is ChangeType.ARCHIVED):
            raise ProtectedMemoryError("Protected memories need human approval", memory_id=str(memory.id))
        for name, value in values.items():
            setattr(memory, name, value)
        if rewrites:
            # A stale vector would describe the old text; without a new one the next sleep re-embeds it.
            memory.embedding, memory.embedding_model = embedding, embedding_model if embedding else None
            memory.token_count = count_tokens(memory.content)
        memory.version += 1
        memory.updated_at = self.clock.now()
        self._record(memory, change, reason)
        return memory

    async def archive(self, memory: Memory, reason: str, *, expected_version: int | None = None) -> Memory:
        if memory.state is MemoryState.ARCHIVED:
            return memory
        return await self.revise(
            memory,
            ChangeType.ARCHIVED,
            reason,
            expected_version=expected_version,
            state_before_archive=memory.state.value,
            state=MemoryState.ARCHIVED,
        )

    async def restore(self, memory: Memory, reason: str) -> Memory:
        if memory.state is not MemoryState.ARCHIVED:
            raise ConflictError("Only archived memories can be restored")
        now = self.clock.now()
        rival = None
        if memory.claim_key:
            rival = await self.db.scalar(
                select(Memory.id)
                .where(
                    Memory.agent_id == self.agent.id,
                    Memory.claim_key == memory.claim_key,
                    Memory.claim_value != memory.claim_value,
                    Memory.state != MemoryState.ARCHIVED,
                )
                .limit(1)
            )
        return await self.revise(
            memory,
            ChangeType.RESTORED,
            reason,
            state=MemoryState(memory.state_before_archive or MemoryState.PROVISIONAL),
            state_before_archive=None,
            conflicted=rival is not None,
            expires_at=None,
            # Forgetting leaves restored memories alone: a person decided to keep them.
            meta={**memory.meta, "restored_at": now.isoformat()},
        )

    async def link(self, links: Sequence[NewLink]) -> None:
        """Create typed edges; an edge that exists gets the new weight and basis."""
        if not links:
            return
        now = self.clock.now()
        statement = insert(MemoryRelationship).values(
            [
                {"id": uuid.uuid4(), "agent_id": self.agent.id, "created_at": now, **x.model_dump()}
                for x in links
            ]
        )
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=["source_id", "target_id", "type"],
                set_={"weight": statement.excluded.weight, "basis": statement.excluded.basis},
            )
        )

    async def add_evidence(
        self, memory_id: uuid.UUID, experience_ids: Iterable[uuid.UUID], stance: EvidenceStance
    ) -> None:
        await self.add_evidence_many([(memory_id, experience_ids, stance)])

    async def add_evidence_many(
        self, items: Iterable[tuple[uuid.UUID, Iterable[uuid.UUID], EvidenceStance]]
    ) -> None:
        """Attach experiences to memories. A later stance for the same pair replaces an earlier one."""
        now = self.clock.now()
        rows = [
            {
                "memory_id": memory_id,
                "experience_id": i,
                "agent_id": self.agent.id,
                "stance": stance,
                "created_at": now,
            }
            for memory_id, experience_ids, stance in items
            for i in sorted(set(experience_ids), key=str)
        ]
        if not rows:
            return
        ids = {r["experience_id"] for r in rows}
        found = set(
            await self.db.scalars(
                select(Experience.id).where(Experience.id.in_(ids), Experience.agent_id == self.agent.id)
            )
        )
        if missing := ids - found:
            raise ValidationFailedError("Evidence not found", experience_ids=sorted(map(str, missing)))
        statement = insert(MemoryEvidence)
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=["memory_id", "experience_id"], set_={"stance": statement.excluded.stance}
            ),
            rows,
        )

    async def _set_entities(self, names: dict[uuid.UUID, list[str]]) -> None:
        clean = {i: {n.strip().lower()[:120] for n in given if n.strip()} for i, given in names.items()}
        unique = sorted(set().union(*clean.values()))
        if not unique:
            return
        await self.db.execute(
            insert(Entity).on_conflict_do_nothing(),
            [{"id": uuid.uuid4(), "agent_id": self.agent.id, "name": n} for n in unique],
        )
        rows = await self.db.execute(
            select(Entity.name, Entity.id).where(Entity.agent_id == self.agent.id, Entity.name.in_(unique))
        )
        ids = {name: entity_id for name, entity_id in rows}
        await self.db.execute(
            insert(MemoryEntity).on_conflict_do_nothing(),
            [
                {"memory_id": memory_id, "entity_id": ids[n], "agent_id": self.agent.id}
                for memory_id, own in clean.items()
                for n in sorted(own)
            ],
        )

    def _record(self, memory: Memory, change: ChangeType, reason: str) -> None:
        self.db.add(
            MemoryVersion(
                memory_id=memory.id,
                agent_id=self.agent.id,
                version=memory.version,
                change_type=change,
                content=memory.content,
                claim_value=memory.claim_value,
                confidence=memory.confidence,
                state=memory.state,
                reason=reason,
                actor=self.actor,
                cycle_id=self.cycle_id,
                created_at=self.clock.now(),
            )
        )
        record_audit(
            self.db,
            self.clock,
            tenant_id=self.agent.tenant_id,
            agent_id=self.agent.id,
            actor=self.actor,
            action=f"memory.{change}",
            target_type="memory",
            target_id=memory.id,
            version=memory.version,
            reason=reason,
        )
        MUTATIONS.labels(change).inc()
