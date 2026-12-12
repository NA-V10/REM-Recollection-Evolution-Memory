"""The sleep plan: every change a cycle wants to make, as validated data.

Stages only add to the plan. ``SleepEngine`` applies it in one transaction after validation.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from rem_engine.core.enums import ChangeType, EvidenceStance
from rem_engine.memory.service import NewLink, NewMemory


class ArchiveKind(StrEnum):
    EXPIRED = "expired"
    DUPLICATE = "duplicate"
    SUPERSEDED = "superseded"
    LOW_VALUE = "low_value"


class CreateOp(BaseModel):
    memory_id: uuid.UUID
    memory: NewMemory
    evidence: list[uuid.UUID] = Field(min_length=1)
    reason: str


class ReviseOp(BaseModel):
    memory_id: uuid.UUID
    expected_version: int
    change: ChangeType
    reason: str
    values: dict[str, Any]


class ArchiveOp(BaseModel):
    memory_id: uuid.UUID
    expected_version: int
    kind: ArchiveKind
    reason: str
    retention: float = 0


class EvidenceOp(BaseModel):
    memory_id: uuid.UUID
    experience_ids: list[uuid.UUID]
    stance: EvidenceStance


class ProposalOp(BaseModel):
    memory_id: uuid.UUID
    proposed_content: str
    proposed_claim_value: str | None
    evidence_ids: list[uuid.UUID]
    reason: str


class SleepPlan(BaseModel):
    creates: list[CreateOp] = []
    revisions: list[ReviseOp] = []
    archives: list[ArchiveOp] = []
    evidence: list[EvidenceOp] = []
    links: list[NewLink] = []
    proposals: list[ProposalOp] = []
    vectors: dict[uuid.UUID, list[float]] = {}
    rejected: list[str] = []
    warnings: list[str] = []

    def archived_ids(self) -> set[uuid.UUID]:
        return {a.memory_id for a in self.archives}

    def link(self, op: NewLink) -> None:
        if not any(
            (x.source_id, x.target_id, x.type) == (op.source_id, op.target_id, op.type) for x in self.links
        ):
            self.links.append(op)


class EvidenceRef(BaseModel):
    """Where one piece of evidence came from. Sessions, not events, count as independent."""

    experience_id: uuid.UUID
    session_id: uuid.UUID
    occurred_at: datetime
