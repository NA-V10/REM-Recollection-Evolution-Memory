"""The only module that mutates memories. Each change writes a version row and an audit row."""

import uuid
from collections.abc import Iterable, Sequence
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
        now = self.clock.now()
        memory = Memory(
            id=memory_id or uuid.uuid4(),
            agent_id=self.agent.id,
            **new.model_dump(exclude={"entities", "observed_at"}),
            version=1,
            embedding=embedding,
            embedding_model=embedding_model if embedding else None,
            token_count=count_tokens(new.content),
            observed_at=new.observed_at or now,
            created_at=now,
            updated_at=now,
        )
        self.db.add(memory)
        await self.db.flush()
        await self.add_evidence(memory.id, evidence, EvidenceStance.SUPPORTS)
        await self.set_entities(memory.id, new.entities)
        self._record(memory, ChangeType.CREATED, reason)
        return memory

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
        ids = set(experience_ids)
        if not ids:
            return
        found = set(
            await self.db.scalars(
                select(Experience.id).where(Experience.id.in_(ids), Experience.agent_id == self.agent.id)
            )
        )
        if missing := ids - found:
            raise ValidationFailedError("Evidence not found", experience_ids=sorted(map(str, missing)))
        now = self.clock.now()
        rows = [
            {
                "memory_id": memory_id,
                "experience_id": i,
                "agent_id": self.agent.id,
                "stance": stance,
                "created_at": now,
            }
            for i in ids
        ]
        statement = insert(MemoryEvidence).values(rows)
        await self.db.execute(
            statement.on_conflict_do_update(
                index_elements=["memory_id", "experience_id"], set_={"stance": statement.excluded.stance}
            )
        )

    async def set_entities(self, memory_id: uuid.UUID, names: Iterable[str]) -> None:
        unique = sorted({n.strip().lower()[:120] for n in names if n.strip()})
        if not unique:
            return
        await self.db.execute(
            insert(Entity)
            .values([{"id": uuid.uuid4(), "agent_id": self.agent.id, "name": n} for n in unique])
            .on_conflict_do_nothing()
        )
        ids = await self.db.scalars(
            select(Entity.id).where(Entity.agent_id == self.agent.id, Entity.name.in_(unique))
        )
        await self.db.execute(
            insert(MemoryEntity)
            .values([{"memory_id": memory_id, "entity_id": i, "agent_id": self.agent.id} for i in ids])
            .on_conflict_do_nothing()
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
