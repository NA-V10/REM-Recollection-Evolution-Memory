"""Human decisions on changes to protected memories."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.enums import ChangeType, EvidenceStance, MemoryState, ProposalStatus
from rem_engine.core.errors import ConflictError, NotFoundError
from rem_engine.core.models import Agent, ChangeProposal, MemoryEvidence
from rem_engine.governance.audit import record_audit
from rem_engine.memory.providers import Embedder
from rem_engine.memory.service import MemoryService


async def decide_proposal(
    db: AsyncSession,
    clock: Clock,
    embedder: Embedder,
    agent: Agent,
    proposal_id: uuid.UUID,
    *,
    approve: bool,
    actor: str,
) -> ChangeProposal:
    """Apply or reject a proposal. Approval writes a new version of the protected memory."""
    proposal = await db.scalar(
        select(ChangeProposal)
        .where(ChangeProposal.id == proposal_id, ChangeProposal.agent_id == agent.id)
        .with_for_update()
    )
    if proposal is None:
        raise NotFoundError("Proposal not found")
    if proposal.status is not ProposalStatus.PENDING:
        raise ConflictError(f"The proposal is already {proposal.status}")
    if approve:
        service = MemoryService(db, clock, agent, actor)
        memory = await service.get(proposal.memory_id, lock=True)
        if memory.state is MemoryState.ARCHIVED:
            raise ConflictError("The memory is archived; restore it first")
        earlier = await db.scalars(
            select(MemoryEvidence.experience_id).where(MemoryEvidence.memory_id == memory.id)
        )
        await service.add_evidence(memory.id, list(earlier), EvidenceStance.HISTORICAL)
        evidence = [uuid.UUID(i) for i in proposal.evidence_ids]
        await service.add_evidence(memory.id, evidence, EvidenceStance.SUPPORTS)
        vector = (await embedder.embed([proposal.proposed_content]))[0]
        await service.revise(
            memory,
            ChangeType.RECONSOLIDATED,
            f"Approved by {actor}: {proposal.reason}",
            embedding=vector,
            embedding_model=embedder.name,
            content=proposal.proposed_content,
            claim_value=proposal.proposed_claim_value,
            conflicted=False,
            observed_at=clock.now(),
        )
    proposal.status = ProposalStatus.APPROVED if approve else ProposalStatus.REJECTED
    proposal.decided_at, proposal.decided_by = clock.now(), actor
    record_audit(
        db,
        clock,
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        actor=actor,
        action=f"proposal.{proposal.status}",
        target_type="change_proposal",
        target_id=proposal.id,
        memory_id=str(proposal.memory_id),
    )
    return proposal
