"""Approval queue and audit log."""

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from rem_api.deps import Admin, AgentDep, Db, StateDep
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import AuditOut, ProposalOut
from rem_engine.core.enums import ProposalStatus
from rem_engine.core.models import Agent, AuditLog, ChangeProposal, Memory
from rem_engine.governance.proposals import decide_proposal

router = APIRouter(tags=["governance"])


async def _proposals_out(db: Db, rows: list[ChangeProposal]) -> list[ProposalOut]:
    found = await db.execute(
        select(Memory.id, Memory.content).where(Memory.id.in_([p.memory_id for p in rows]))
    )
    current = {i: content for i, content in found}
    copied = set(ProposalOut.model_fields) - {"current_content"}
    return [
        ProposalOut(current_content=current[p.memory_id], **{n: getattr(p, n) for n in copied}) for p in rows
    ]


@router.get("/proposals")
async def list_proposals(
    db: Db,
    agent: AgentDep,
    status: ProposalStatus | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[ProposalOut]:
    """Changes to protected memories that sleep proposed."""
    query = select(ChangeProposal).where(ChangeProposal.agent_id == agent.id)
    if status:
        query = query.where(ChangeProposal.status == status)
    rows, following = await paginate(db, query, ChangeProposal.created_at, ChangeProposal.id, limit, cursor)
    return Page(items=await _proposals_out(db, rows), next_cursor=following)


async def _decide(
    db: Db, state: StateDep, agent: Agent, proposal_id: uuid.UUID, actor: str, approve: bool
) -> ProposalOut:
    proposal = await decide_proposal(
        db, state.clock, state.embedder, agent, proposal_id, approve=approve, actor=actor
    )
    await db.flush()
    return (await _proposals_out(db, [proposal]))[0]


@router.post("/proposals/{proposal_id}/approve")
async def approve(
    proposal_id: uuid.UUID, db: Db, state: StateDep, agent: AgentDep, principal: Admin
) -> ProposalOut:
    return await _decide(db, state, agent, proposal_id, principal.actor, True)


@router.post("/proposals/{proposal_id}/reject")
async def reject(
    proposal_id: uuid.UUID, db: Db, state: StateDep, agent: AgentDep, principal: Admin
) -> ProposalOut:
    return await _decide(db, state, agent, proposal_id, principal.actor, False)


@router.get("/audit-logs")
async def list_audit_logs(
    db: Db,
    agent: AgentDep,
    principal: Admin,
    action: str | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[AuditOut]:
    query = select(AuditLog).where(AuditLog.agent_id == agent.id, AuditLog.tenant_id == principal.tenant_id)
    if action:
        query = query.where(AuditLog.action == action)
    rows, following = await paginate(db, query, AuditLog.created_at, AuditLog.id, limit, cursor)
    return Page(items=[AuditOut.model_validate(a) for a in rows], next_cursor=following)
