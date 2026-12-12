"""Experience collector: validate, redact, deduplicate, store and encode."""

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import AgentConfig
from rem_engine.core.enums import EventType, MemoryType, Outcome
from rem_engine.core.errors import NotFoundError, ProviderError
from rem_engine.core.models import Agent, Experience, Session
from rem_engine.core.telemetry import EXPERIENCES
from rem_engine.governance.safety import looks_like_injection, redact_metadata, redact_secrets
from rem_engine.memory.providers import Embedder
from rem_engine.memory.service import Creation, MemoryService, NewMemory
from rem_engine.memory.text import extract_entities, is_preference, normalize_whitespace

log = logging.getLogger(__name__)

_BASE_IMPORTANCE = {
    EventType.TASK_OUTCOME: 0.7,
    EventType.FEEDBACK: 0.7,
    EventType.DECISION: 0.6,
    EventType.USER_MESSAGE: 0.5,
    EventType.OBSERVATION: 0.5,
    EventType.TRAJECTORY: 0.5,
    EventType.AGENT_RESPONSE: 0.35,
    EventType.TOOL_OUTPUT: 0.3,
    EventType.TOOL_CALL: 0.2,
}


class ExperienceIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=200)
    event_type: EventType
    content: str = Field(min_length=1, max_length=50_000)
    source: str = Field("agent", min_length=1, max_length=100)
    outcome: Outcome | None = None
    task: str | None = Field(None, max_length=300, description="Kind of task, for learning procedures")
    approach: str | None = Field(None, max_length=300, description="What was tried for that task")
    importance: float | None = Field(None, ge=0, le=1)
    metadata: dict[str, Any] = {}
    occurred_at: datetime | None = None
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)

    @field_validator("content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = normalize_whitespace(value.replace("\x00", ""))
        if not value:
            raise ValueError("content must not be blank")
        return value

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


@dataclass(frozen=True)
class IngestResult:
    experience: Experience
    duplicate: bool


def score_importance(item: ExperienceIn) -> float:
    """Initial importance from the event type, the outcome and whether it states a preference."""
    if item.importance is not None:
        return item.importance
    score = _BASE_IMPORTANCE[item.event_type]
    if item.outcome is Outcome.FAILURE:
        score += 0.15  # failures are the more informative outcome
    elif item.outcome is Outcome.SUCCESS:
        score += 0.1
    if item.source == "user" and is_preference(item.content):
        score = max(score, 0.9)
    return round(min(score, 1.0), 3)


def dedup_key(item: ExperienceIn) -> str:
    """Identify a re-delivered event.

    Without a timestamp or explicit key, identical events in one session count as one.
    """
    if item.idempotency_key:
        return f"key:{item.idempotency_key}"
    parts = [
        item.session_id,
        item.event_type,
        item.source,
        item.content.lower(),
        item.task or "",
        item.approach or "",
        item.outcome or "",
        item.occurred_at.astimezone(UTC).isoformat() if item.occurred_at else "",
    ]
    return "sha256:" + hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


class ExperienceCollector:
    def __init__(
        self,
        db: AsyncSession,
        clock: Clock,
        embedder: Embedder,
        agent: Agent,
        config: AgentConfig,
        actor: str,
    ) -> None:
        self.db, self.clock, self.embedder, self.agent, self.config = db, clock, embedder, agent, config
        self.memories = MemoryService(db, clock, agent, actor)

    async def ensure_session(self, external_id: str, started_at: datetime | None = None) -> Session:
        """Get or create a session. Two concurrent first events resolve to the same row."""
        return (await self._ensure_sessions({external_id: started_at}))[external_id]

    async def _ensure_sessions(self, started: dict[str, datetime | None]) -> dict[str, Session]:
        now = self.clock.now()
        rows = [
            {"id": uuid.uuid4(), "agent_id": self.agent.id, "external_id": i, "started_at": at or now}
            for i, at in sorted(started.items())
        ]
        await self.db.execute(insert(Session).on_conflict_do_nothing(), rows)
        found = await self.db.scalars(
            select(Session).where(Session.agent_id == self.agent.id, Session.external_id.in_(started))
        )
        return {s.external_id: s for s in found}

    async def end_session(self, external_id: str, outcome: Outcome | None) -> Session:
        session = await self.db.scalar(
            select(Session).where(Session.agent_id == self.agent.id, Session.external_id == external_id)
        )
        if session is None:
            raise NotFoundError(f"Session '{external_id}' does not exist")
        session.ended_at = session.ended_at or self.clock.now()
        session.outcome = outcome or session.outcome
        return session

    async def ingest(self, items: list[ExperienceIn]) -> list[IngestResult]:
        """Store experiences in order. The whole batch is one transaction owned by the caller."""
        if not items:
            return []
        now = self.clock.now()
        started: dict[str, datetime | None] = {}
        for item in items:
            started.setdefault(item.session_id, item.occurred_at)
        sessions = await self._ensure_sessions(started)
        rows = [self._row(item, sessions[item.session_id], now) for item in items]
        await self.db.execute(
            insert(Experience).on_conflict_do_nothing(index_elements=["agent_id", "dedup_key"]),
            sorted(rows, key=lambda row: row["dedup_key"]),  # one order, so that two batches cannot deadlock
        )
        keys = {row["dedup_key"] for row in rows}
        stored = await self.db.scalars(
            select(Experience).where(Experience.agent_id == self.agent.id, Experience.dedup_key.in_(keys))
        )
        by_key = {x.dedup_key: x for x in stored}
        results = [
            # A row that kept its new ID was stored. Any other repeats a stored row or an earlier one here.
            IngestResult(by_key[row["dedup_key"]], duplicate=by_key[row["dedup_key"]].id != row["id"])
            for row in rows
        ]
        self.agent.last_active_at = now
        await self._encode([r.experience for r in results if not r.duplicate])
        for result in results:
            EXPERIENCES.labels("duplicate" if result.duplicate else "stored").inc()
        return results

    def _row(self, item: ExperienceIn, session: Session, now: datetime) -> dict[str, Any]:
        content, redactions = redact_secrets(item.content)
        meta, meta_redactions = redact_metadata(item.metadata)
        if redactions + meta_redactions:
            meta["redactions"] = redactions + meta_redactions
        return {
            "id": uuid.uuid4(),
            "agent_id": self.agent.id,
            "session_id": session.id,
            "event_type": item.event_type,
            "content": content,
            "source": item.source,
            "outcome": item.outcome,
            "task": item.task.strip().lower() if item.task else None,
            "approach": item.approach.strip().lower() if item.approach else None,
            "importance": score_importance(item),
            "meta": meta,
            "occurred_at": item.occurred_at or now,
            "dedup_key": dedup_key(item),
            "suspicious": looks_like_injection(f"{item.content}\n{item.task}\n{item.approach}"),
        }

    async def _encode(self, experiences: list[Experience]) -> None:
        """Write an episodic memory per memorable event so it can be recalled before any sleep."""
        chosen = [x for x in experiences if x.event_type in self.config.encoding.event_types]
        if not chosen:
            return
        vectors: list[list[float]] | list[None]
        try:
            vectors = await self.embedder.embed([x.content for x in chosen])
        except ProviderError as exc:
            # Losing an experience is worse than a late vector; the next sleep cycle backfills it.
            log.warning("embedding_deferred", extra={"error": exc.message, "count": len(chosen)})
            vectors = [None] * len(chosen)
        creations = [
            Creation(
                NewMemory(
                    type=MemoryType.EPISODIC,
                    content=x.content,
                    importance=x.importance,
                    source=x.source,
                    entities=extract_entities(x.content) + [v for v in (x.task, x.approach) if v],
                    observed_at=x.occurred_at,
                    meta={"event_type": x.event_type.value, **({"suspicious": True} if x.suspicious else {})},
                ),
                "Encoded from experience",
                embedding=vector,
                evidence=[x.id],
            )
            for x, vector in zip(chosen, vectors, strict=True)
        ]
        await self.memories.create_many(creations, self.embedder.name)
