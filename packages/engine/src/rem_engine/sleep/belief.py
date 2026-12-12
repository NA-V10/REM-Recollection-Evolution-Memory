"""Working copy of one derived memory while a cycle reasons about it."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from rem_engine.core.config import ConsolidationPolicy, MaturationPolicy
from rem_engine.core.enums import ChangeType, EvidenceStance, MemoryState, MemoryType
from rem_engine.core.models import Memory
from rem_engine.memory.service import NewMemory
from rem_engine.sleep.plan import CreateOp, EvidenceOp, EvidenceRef, ReviseOp, SleepPlan

_PRIORITY = [ChangeType.MATURED, ChangeType.CONFLICT_FLAGGED, ChangeType.RECONSOLIDATED]
_AUTHORITATIVE_CONFIDENCE = 0.9


def confidence(supporting_sessions: int, contradicting_sessions: int) -> float:
    """Posterior mean of a Beta(1, 1) prior: 0.67 after one session, 0.8 after three."""
    return (supporting_sessions + 1) / (supporting_sessions + contradicting_sessions + 2)


@dataclass
class Belief:
    id: uuid.UUID
    type: MemoryType
    content: str
    created_at: datetime
    observed_at: datetime
    claim_key: str | None = None
    claim_value: str | None = None
    state: MemoryState = MemoryState.PROVISIONAL
    confidence: float = 0.5
    importance: float = 0.5
    protected: bool = False
    conflicted: bool = False
    is_hypothesis: bool = False
    is_preference: bool = False
    entities: set[str] = field(default_factory=set)
    evidence: dict[uuid.UUID, tuple[EvidenceRef, EvidenceStance]] = field(default_factory=dict)
    original: Memory | None = None
    new_evidence: set[uuid.UUID] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    change: ChangeType = ChangeType.MATURED
    superseded_by: uuid.UUID | None = None
    seq: int = 0  # order of creation inside a cycle; 0 for stored memories

    @classmethod
    def from_memory(cls, m: Memory, evidence: list[tuple[EvidenceRef, EvidenceStance]]) -> "Belief":
        return cls(
            id=m.id,
            type=m.type,
            content=m.content,
            created_at=m.created_at,
            observed_at=m.observed_at,
            claim_key=m.claim_key,
            claim_value=m.claim_value,
            state=m.state,
            confidence=m.confidence,
            importance=m.importance,
            protected=m.protected,
            conflicted=m.conflicted,
            is_hypothesis=m.is_hypothesis,
            is_preference=bool(m.meta.get("preference")),
            evidence={ref.experience_id: (ref, stance) for ref, stance in evidence},
            original=m,
        )

    def add(self, refs: list[EvidenceRef], stance: EvidenceStance) -> bool:
        """Attach evidence. Returns whether anything changed."""
        changed = False
        for ref in refs:
            current = self.evidence.get(ref.experience_id)
            if current is None or current[1] is not stance:
                self.evidence[ref.experience_id] = (ref, stance)
                self.new_evidence.add(ref.experience_id)
                changed = True
                if stance is EvidenceStance.SUPPORTS:
                    self.observed_at = max(self.observed_at, ref.occurred_at)
        return changed

    def oppose(self, refs: list[EvidenceRef], stance: EvidenceStance) -> None:
        """Attach evidence for a rival value. An experience cited for both still supports this one."""
        supporting = {r.experience_id for r in self.refs(EvidenceStance.SUPPORTS)}
        self.add([r for r in refs if r.experience_id not in supporting], stance)

    def refs(self, stance: EvidenceStance) -> list[EvidenceRef]:
        return [ref for ref, s in self.evidence.values() if s is stance]

    def sessions(self, stance: EvidenceStance, after: datetime | None = None) -> set[uuid.UUID]:
        return {r.session_id for r in self.refs(stance) if after is None or r.occurred_at > after}

    def note(self, change: ChangeType, reason: str) -> None:
        if _PRIORITY.index(change) > _PRIORITY.index(self.change):
            self.change = change
        if reason not in self.reasons:
            self.reasons.append(reason)

    def mature(self, policy: MaturationPolicy, limits: ConsolidationPolicy, now: datetime) -> None:
        """Set confidence and state from independent evidence."""
        support = len(self.sessions(EvidenceStance.SUPPORTS))
        against = len(self.sessions(EvidenceStance.CONTRADICTS))
        if not support:
            return  # written directly through the API; there is no evidence to reason from
        value = confidence(support, against)
        if self.is_preference:
            value = max(value, _AUTHORITATIVE_CONFIDENCE)  # people are right about their own preferences
        if self.is_hypothesis:
            value = min(value, limits.hypothesis_cap)
        self.confidence = round(value, 4)
        if not policy.enabled:
            return
        old_enough = now - self.created_at >= timedelta(hours=policy.min_stable_age_hours)
        if self.is_hypothesis:
            state = MemoryState.PROVISIONAL
        elif (
            support >= policy.stable_sessions
            and self.confidence >= policy.stable_confidence
            and not self.conflicted
            and old_enough
        ):
            state = MemoryState.STABLE
        elif support >= policy.developing_sessions and self.confidence >= 0.5:
            state = MemoryState.DEVELOPING
        else:
            state = MemoryState.PROVISIONAL
        if state is not self.state:
            self.note(
                ChangeType.MATURED,
                f"{self.state} → {state}: {support} supporting and {against} contradicting sessions",
            )
            self.state = state

    def compile(self, plan: SleepPlan) -> None:
        """Express the difference from the stored memory as plan operations."""
        if self.original is None:
            plan.creates.append(
                CreateOp(
                    memory_id=self.id,
                    memory=NewMemory(
                        type=self.type,
                        content=self.content,
                        claim_key=self.claim_key,
                        claim_value=self.claim_value,
                        confidence=self.confidence,
                        importance=self.importance,
                        state=self.state,
                        protected=self.protected,
                        conflicted=self.conflicted,
                        is_hypothesis=self.is_hypothesis,
                        source="sleep",
                        meta={"preference": True} if self.is_preference else {},
                        entities=sorted(self.entities),
                        observed_at=self.observed_at,
                    ),
                    evidence=[r.experience_id for r in self.refs(EvidenceStance.SUPPORTS)],
                    reason="; ".join(self.reasons) or "Derived from experience",
                )
            )
            stances = [EvidenceStance.CONTRADICTS, EvidenceStance.HISTORICAL]
        else:
            fields = ("content", "claim_value", "confidence", "state", "conflicted", "is_hypothesis")
            values = {f: getattr(self, f) for f in fields if getattr(self, f) != getattr(self.original, f)}
            if self.observed_at != self.original.observed_at:
                values["observed_at"] = self.observed_at  # recall prefers what was confirmed recently
            if values:
                plan.revisions.append(
                    ReviseOp(
                        memory_id=self.id,
                        expected_version=self.original.version,
                        change=self.change,
                        reason="; ".join(self.reasons) or "Confidence updated from evidence",
                        values=values,
                    )
                )
            stances = list(EvidenceStance)
        for stance in stances:
            ids = [
                r.experience_id
                for r in self.refs(stance)
                if self.original is None or r.experience_id in self.new_evidence
            ]
            if ids:
                plan.evidence.append(EvidenceOp(memory_id=self.id, experience_ids=ids, stance=stance))
