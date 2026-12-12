"""Relational schema. ``docs/architecture/database-schema.md`` explains the design."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from rem_engine.core import enums as e
from rem_engine.core.config import EMBEDDING_DIM


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True), dict[str, Any]: JSONB, list[Any]: JSONB}


def _enum(cls: type[StrEnum]) -> Enum:
    """A text column with a CHECK constraint; easier to migrate than a native enum."""
    return Enum(
        cls,
        native_enum=False,
        create_constraint=True,
        length=32,
        name=cls.__name__.lower(),
        values_callable=lambda members: [m.value for m in members],
    )


def _agent_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))


def _memory_fk(column: str) -> ForeignKeyConstraint:
    """References (memory, agent) so a row can never join memories of two agents."""
    return ForeignKeyConstraint(
        [column, "agent_id"], ["memories.id", "memories.agent_id"], ondelete="CASCADE"
    )


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class CreatedMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Tenant(IdMixin, CreatedMixin, Base):
    __tablename__ = "tenants"
    name: Mapped[str] = mapped_column(unique=True)


class ApiKey(IdMixin, CreatedMixin, Base):
    __tablename__ = "api_keys"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    name: Mapped[str]
    key_hash: Mapped[str] = mapped_column(unique=True)
    role: Mapped[e.Role] = mapped_column(_enum(e.Role))
    revoked_at: Mapped[datetime | None]


class Agent(IdMixin, CreatedMixin, Base):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    slug: Mapped[str]
    name: Mapped[str]
    last_active_at: Mapped[datetime | None]


class AgentConfiguration(Base):
    __tablename__ = "agent_configurations"
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    config: Mapped[dict[str, Any]]
    version: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Session(IdMixin, Base):
    __tablename__ = "sessions"
    __table_args__ = (UniqueConstraint("agent_id", "external_id"), UniqueConstraint("id", "agent_id"))
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    external_id: Mapped[str]
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    outcome: Mapped[e.Outcome | None] = mapped_column(_enum(e.Outcome))


class Experience(IdMixin, CreatedMixin, Base):
    __tablename__ = "experiences"
    __table_args__ = (
        UniqueConstraint("agent_id", "dedup_key"),
        UniqueConstraint("id", "agent_id"),
        ForeignKeyConstraint(
            ["session_id", "agent_id"], ["sessions.id", "sessions.agent_id"], ondelete="CASCADE"
        ),
        Index("ix_experiences_agent_occurred", "agent_id", "occurred_at"),
        Index("ix_experiences_pending", "agent_id", postgresql_where=text("consolidated_at IS NULL")),
        CheckConstraint("importance BETWEEN 0 AND 1", name="importance_range"),
    )
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    session_id: Mapped[uuid.UUID] = mapped_column(index=True)
    event_type: Mapped[e.EventType] = mapped_column(_enum(e.EventType))
    content: Mapped[str]
    source: Mapped[str]
    outcome: Mapped[e.Outcome | None] = mapped_column(_enum(e.Outcome))
    task: Mapped[str | None]
    approach: Mapped[str | None]
    importance: Mapped[float]
    meta: Mapped[dict[str, Any]] = mapped_column("metadata")
    occurred_at: Mapped[datetime]
    dedup_key: Mapped[str]
    suspicious: Mapped[bool] = mapped_column(default=False)
    consolidated_at: Mapped[datetime | None]


class Memory(IdMixin, Base):
    __tablename__ = "memories"
    __table_args__ = (
        UniqueConstraint("id", "agent_id"),
        Index("ix_memories_agent_state_type", "agent_id", "state", "type"),
        Index("ix_memories_claim", "agent_id", "claim_key", postgresql_where=text("claim_key IS NOT NULL")),
        Index("ix_memories_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_memories_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("importance BETWEEN 0 AND 1", name="importance_range"),
    )
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    type: Mapped[e.MemoryType] = mapped_column(_enum(e.MemoryType))
    state: Mapped[e.MemoryState] = mapped_column(_enum(e.MemoryState))
    state_before_archive: Mapped[str | None]
    content: Mapped[str]
    claim_key: Mapped[str | None]
    claim_value: Mapped[str | None]
    confidence: Mapped[float]
    importance: Mapped[float]
    protected: Mapped[bool] = mapped_column(default=False)
    conflicted: Mapped[bool] = mapped_column(default=False)
    is_hypothesis: Mapped[bool] = mapped_column(default=False)
    source: Mapped[str]
    meta: Mapped[dict[str, Any]] = mapped_column("metadata")
    version: Mapped[int] = mapped_column(default=1)
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBEDDING_DIM), deferred=True)
    embedding_model: Mapped[str | None]
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', content)", persisted=True), deferred=True
    )
    token_count: Mapped[int]
    access_count: Mapped[int] = mapped_column(default=0)
    last_accessed_at: Mapped[datetime | None]
    observed_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class MemoryVersion(IdMixin, Base):
    __tablename__ = "memory_versions"
    __table_args__ = (
        UniqueConstraint("memory_id", "version"),
        Index("ix_memory_versions_agent_created", "agent_id", "created_at"),
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memories.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    version: Mapped[int]
    change_type: Mapped[e.ChangeType] = mapped_column(_enum(e.ChangeType))
    content: Mapped[str]
    claim_value: Mapped[str | None]
    confidence: Mapped[float]
    state: Mapped[e.MemoryState] = mapped_column(_enum(e.MemoryState))
    reason: Mapped[str]
    actor: Mapped[str]
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sleep_cycles.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime]


class MemoryEvidence(Base):
    __tablename__ = "memory_evidence"
    __table_args__ = (
        _memory_fk("memory_id"),
        ForeignKeyConstraint(
            ["experience_id", "agent_id"], ["experiences.id", "experiences.agent_id"], ondelete="CASCADE"
        ),
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    experience_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, index=True)
    agent_id: Mapped[uuid.UUID]
    stance: Mapped[e.EvidenceStance] = mapped_column(_enum(e.EvidenceStance))
    created_at: Mapped[datetime]


class MemoryRelationship(IdMixin, Base):
    __tablename__ = "memory_relationships"
    __table_args__ = (
        UniqueConstraint("source_id", "target_id", "type"),
        _memory_fk("source_id"),
        _memory_fk("target_id"),
        CheckConstraint("source_id <> target_id", name="no_self_link"),
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_id: Mapped[uuid.UUID]
    target_id: Mapped[uuid.UUID] = mapped_column(index=True)
    type: Mapped[e.RelationType] = mapped_column(_enum(e.RelationType))
    weight: Mapped[float]
    basis: Mapped[str]
    is_hypothesis: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime]


class Entity(IdMixin, CreatedMixin, Base):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("agent_id", "name"), UniqueConstraint("id", "agent_id"))
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    name: Mapped[str]


class MemoryEntity(Base):
    __tablename__ = "memory_entities"
    __table_args__ = (
        _memory_fk("memory_id"),
        ForeignKeyConstraint(
            ["entity_id", "agent_id"], ["entities.id", "entities.agent_id"], ondelete="CASCADE"
        ),
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, index=True)
    agent_id: Mapped[uuid.UUID]


class SleepCycle(IdMixin, Base):
    __tablename__ = "sleep_cycles"
    __table_args__ = (
        Index(
            "uq_sleep_cycles_active",
            "agent_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        UniqueConstraint("agent_id", "idempotency_key"),
        Index("ix_sleep_cycles_agent_requested", "agent_id", "requested_at"),
    )
    agent_id: Mapped[uuid.UUID] = _agent_fk()
    status: Mapped[e.CycleStatus] = mapped_column(_enum(e.CycleStatus))
    trigger: Mapped[e.SleepTrigger] = mapped_column(_enum(e.SleepTrigger))
    idempotency_key: Mapped[str | None]
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    attempt: Mapped[int] = mapped_column(default=0)
    current_stage: Mapped[str | None]
    requested_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    errors: Mapped[list[Any]] = mapped_column(default=list)
    report: Mapped[dict[str, Any] | None]


class SleepStageRun(IdMixin, Base):
    __tablename__ = "sleep_stage_runs"
    __table_args__ = (UniqueConstraint("cycle_id", "attempt", "stage"),)
    cycle_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sleep_cycles.id", ondelete="CASCADE"))
    attempt: Mapped[int]
    stage: Mapped[str]
    position: Mapped[int]
    status: Mapped[e.CycleStatus] = mapped_column(_enum(e.CycleStatus))
    started_at: Mapped[datetime]
    duration_ms: Mapped[float | None]
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    checkpoint: Mapped[dict[str, Any] | None]
    error: Mapped[str | None]


class SleepCycleExperience(Base):
    __tablename__ = "sleep_cycle_experiences"
    cycle_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sleep_cycles.id", ondelete="CASCADE"), primary_key=True
    )
    experience_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiences.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    selection_score: Mapped[float]


class ConsolidationJob(IdMixin, Base):
    __tablename__ = "consolidation_jobs"
    __table_args__ = (
        Index(
            "ix_consolidation_jobs_claim",
            "available_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        CheckConstraint("(cycle_id IS NULL) <> (evaluation_id IS NULL)", name="one_target"),
    )
    type: Mapped[e.JobType] = mapped_column(_enum(e.JobType))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sleep_cycles.id", ondelete="CASCADE"), unique=True
    )
    evaluation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evaluations.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[e.CycleStatus] = mapped_column(_enum(e.CycleStatus))
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int]
    available_at: Mapped[datetime]
    lease_token: Mapped[uuid.UUID | None]
    lease_expires_at: Mapped[datetime | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime]


class ChangeProposal(IdMixin, Base):
    """A change to a protected memory, waiting for a human decision."""

    __tablename__ = "change_proposals"
    __table_args__ = (
        _memory_fk("memory_id"),
        Index("ix_change_proposals_agent_status", "agent_id", "status"),
    )
    agent_id: Mapped[uuid.UUID]
    memory_id: Mapped[uuid.UUID]
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sleep_cycles.id", ondelete="SET NULL"))
    status: Mapped[e.ProposalStatus] = mapped_column(_enum(e.ProposalStatus))
    proposed_content: Mapped[str]
    proposed_claim_value: Mapped[str | None]
    evidence_ids: Mapped[list[Any]]
    reason: Mapped[str]
    created_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[str | None]


class Evaluation(IdMixin, Base):
    __tablename__ = "evaluations"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str]
    status: Mapped[e.CycleStatus] = mapped_column(_enum(e.CycleStatus))
    config: Mapped[dict[str, Any]]
    summary: Mapped[dict[str, Any] | None]
    error: Mapped[str | None]
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]


class EvaluationResult(IdMixin, Base):
    __tablename__ = "evaluation_results"
    __table_args__ = (UniqueConstraint("evaluation_id", "configuration", "seed"),)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"))
    configuration: Mapped[str]
    seed: Mapped[int]
    metrics: Mapped[dict[str, Any]]


class AuditLog(IdMixin, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str]
    action: Mapped[str]
    target_type: Mapped[str]
    target_id: Mapped[str]
    details: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]
