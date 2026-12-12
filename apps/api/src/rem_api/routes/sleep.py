"""Sleep cycles."""

import uuid

from fastapi import APIRouter, Response, status
from sqlalchemy import select

from rem_api.deps import AgentDep, Db, StateDep, WritableAgent, Writer
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import CycleDetail, CycleOut, SleepIn, StageOut, VersionOut
from rem_engine.core.enums import CycleStatus, SleepTrigger
from rem_engine.core.errors import NotFoundError
from rem_engine.core.models import MemoryVersion, SleepCycle, SleepCycleExperience, SleepStageRun
from rem_engine.memory.agents import get_config
from rem_engine.sleep import jobs

router = APIRouter(prefix="/sleep", tags=["sleep"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_sleep(
    response: Response,
    db: Db,
    state: StateDep,
    agent: WritableAgent,
    principal: Writer,
    body: SleepIn | None = None,
) -> CycleOut:
    """Queue a sleep cycle. If one is already active it is returned with status 200."""
    config = await get_config(db, agent.id)
    cycle, created = await jobs.request_sleep(
        db,
        state.clock,
        agent,
        SleepTrigger.MANUAL,
        principal.actor,
        max_attempts=config.sleep.max_attempts,
        idempotency_key=body.idempotency_key if body else None,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return CycleOut.model_validate(cycle)


@router.get("")
async def list_cycles(
    db: Db, agent: AgentDep, status: CycleStatus | None = None, limit: Limit = 50, cursor: Cursor = None
) -> Page[CycleOut]:
    query = select(SleepCycle).where(SleepCycle.agent_id == agent.id)
    if status:
        query = query.where(SleepCycle.status == status)
    rows, following = await paginate(db, query, SleepCycle.requested_at, SleepCycle.id, limit, cursor)
    return Page(items=[CycleOut.model_validate(c) for c in rows], next_cursor=following)


@router.get("/{cycle_id}")
async def read_cycle(cycle_id: uuid.UUID, db: Db, agent: AgentDep) -> CycleDetail:
    """One cycle with its stages, inputs, memory changes and report."""
    cycle = await db.scalar(
        select(SleepCycle).where(SleepCycle.id == cycle_id, SleepCycle.agent_id == agent.id)
    )
    if cycle is None:
        raise NotFoundError("Sleep cycle not found")
    stages = await db.scalars(
        select(SleepStageRun)
        .where(SleepStageRun.cycle_id == cycle_id)
        .order_by(SleepStageRun.attempt, SleepStageRun.position)
    )
    inputs = await db.scalars(
        select(SleepCycleExperience.experience_id).where(SleepCycleExperience.cycle_id == cycle_id)
    )
    changes = await db.scalars(
        select(MemoryVersion)
        .where(MemoryVersion.cycle_id == cycle_id)
        .order_by(MemoryVersion.created_at, MemoryVersion.id)
        .limit(500)
    )
    return CycleDetail(
        **CycleOut.model_validate(cycle).model_dump(),
        report=cycle.report,
        stages=[StageOut.model_validate(s) for s in stages],
        experience_ids=list(inputs),
        changes=[VersionOut.model_validate(v) for v in changes],
    )


@router.post("/{cycle_id}/cancel")
async def cancel_cycle(
    cycle_id: uuid.UUID, db: Db, state: StateDep, agent: AgentDep, principal: Writer
) -> CycleOut:
    """Cancel a queued cycle at once. A running one stops before its next stage and changes nothing."""
    cycle = await jobs.cancel_cycle(db, state.clock, agent, cycle_id, principal.actor)
    return CycleOut.model_validate(cycle)
