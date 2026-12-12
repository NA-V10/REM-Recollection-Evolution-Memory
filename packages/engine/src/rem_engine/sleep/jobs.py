"""Durable job queue on PostgreSQL.

Lease arithmetic uses the database clock, so workers on different machines agree about expiry.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.enums import CycleStatus, JobType, SleepTrigger
from rem_engine.core.errors import ConflictError, LeaseLostError, NotFoundError
from rem_engine.core.models import Agent, ConsolidationJob, Evaluation, SleepCycle
from rem_engine.core.telemetry import CYCLES
from rem_engine.governance.audit import record_audit

ACTIVE = (CycleStatus.PENDING, CycleStatus.RUNNING)
_MAX_BACKOFF_SECONDS = 600


@dataclass(frozen=True)
class Lease:
    job_id: uuid.UUID
    type: JobType
    target_id: uuid.UUID
    token: uuid.UUID
    attempt: int
    max_attempts: int


async def request_sleep(
    db: AsyncSession,
    clock: Clock,
    agent: Agent,
    trigger: SleepTrigger,
    actor: str,
    *,
    max_attempts: int = 3,
    idempotency_key: str | None = None,
) -> tuple[SleepCycle, bool]:
    """Queue a cycle, or return the one that already answers this request."""
    if found := await _matching_cycle(db, agent.id, idempotency_key):
        return found, False
    cycle = SleepCycle(
        id=uuid.uuid4(),
        agent_id=agent.id,
        status=CycleStatus.PENDING,
        trigger=trigger,
        idempotency_key=idempotency_key,
        requested_at=clock.now(),
    )
    try:
        async with db.begin_nested():
            db.add(cycle)
            await db.flush()
            db.add(
                ConsolidationJob(
                    type=JobType.SLEEP,
                    cycle_id=cycle.id,
                    status=CycleStatus.PENDING,
                    max_attempts=max_attempts,
                    available_at=func.now(),
                    created_at=func.now(),
                )
            )
    except IntegrityError:
        # A concurrent request won the partial unique index.
        winner = await _matching_cycle(db, agent.id, idempotency_key)
        if winner is None:
            raise ConflictError("Another sleep request changed state at the same time; try again") from None
        return winner, False
    record_audit(
        db,
        clock,
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        actor=actor,
        action="sleep.requested",
        target_type="sleep_cycle",
        target_id=cycle.id,
        trigger=trigger,
    )
    return cycle, True


async def _matching_cycle(db: AsyncSession, agent_id: uuid.UUID, key: str | None) -> SleepCycle | None:
    if key:
        keyed: SleepCycle | None = await db.scalar(
            select(SleepCycle).where(SleepCycle.agent_id == agent_id, SleepCycle.idempotency_key == key)
        )
        if keyed:
            return keyed
    active: SleepCycle | None = await db.scalar(
        select(SleepCycle).where(SleepCycle.agent_id == agent_id, SleepCycle.status.in_(ACTIVE))
    )
    return active


async def claim(
    db: AsyncSession, type_: JobType, lease_seconds: int, *, target_id: uuid.UUID | None = None
) -> Lease | None:
    """Take the oldest runnable job: pending and due, or running with an expired lease."""
    query = select(ConsolidationJob)
    if target_id is not None:
        query = query.where(ConsolidationJob.cycle_id == target_id)
    job = await db.scalar(
        query.where(
            ConsolidationJob.type == type_,
            or_(
                (ConsolidationJob.status == CycleStatus.PENDING)
                & (ConsolidationJob.available_at <= func.now()),
                (ConsolidationJob.status == CycleStatus.RUNNING)
                & (ConsolidationJob.lease_expires_at < func.now()),
            ),
        )
        .order_by(ConsolidationJob.available_at, ConsolidationJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    target = job.cycle_id or job.evaluation_id
    assert target is not None
    lease = Lease(job.id, job.type, target, uuid.uuid4(), job.attempts + 1, job.max_attempts)
    if job.attempts >= job.max_attempts:
        # Every attempt ended without a report: the process died each time.
        await _finish(db, lease, CycleStatus.FAILED, "Worker stopped responding on every attempt")
        return None
    job.lease_token = lease.token
    job.attempts += 1
    job.status = CycleStatus.RUNNING
    job.lease_expires_at = func.now() + timedelta(seconds=lease_seconds)
    await _set_target(db, lease, CycleStatus.RUNNING)
    return lease


async def heartbeat(db: AsyncSession, lease: Lease, lease_seconds: int) -> None:
    owned = await db.scalar(
        update(ConsolidationJob)
        .where(ConsolidationJob.id == lease.job_id, ConsolidationJob.lease_token == lease.token)
        .where(ConsolidationJob.status == CycleStatus.RUNNING)
        .values(lease_expires_at=func.now() + timedelta(seconds=lease_seconds))
        .returning(ConsolidationJob.id)
    )
    if owned is None:
        raise LeaseLostError("The job lease was taken over")


async def fence(db: AsyncSession, lease: Lease) -> None:
    """Lock the job row for the rest of the transaction and prove this worker still owns it."""
    token = await db.scalar(
        select(ConsolidationJob.lease_token)
        .where(ConsolidationJob.id == lease.job_id, ConsolidationJob.status == CycleStatus.RUNNING)
        .with_for_update()
    )
    if token != lease.token:
        raise LeaseLostError("The job lease was taken over")


async def complete(db: AsyncSession, lease: Lease) -> None:
    await _finish(db, lease, CycleStatus.COMPLETED, None)


async def mark_cancelled(db: AsyncSession, lease: Lease) -> None:
    await fence(db, lease)
    await _finish(db, lease, CycleStatus.CANCELLED, None)


async def fail(db: AsyncSession, lease: Lease, error: str) -> bool:
    """Record a failed attempt. Returns whether the job will be retried."""
    await fence(db, lease)
    if lease.attempt >= lease.max_attempts:
        await _finish(db, lease, CycleStatus.FAILED, error)
        return False
    delay = min(_MAX_BACKOFF_SECONDS, 2**lease.attempt)
    await _requeue(db, lease, timedelta(seconds=delay), lease.attempt, error)
    return True


async def release(db: AsyncSession, lease: Lease) -> None:
    """Hand a job back during graceful shutdown, without counting the attempt."""
    await fence(db, lease)
    await _requeue(db, lease, timedelta(0), lease.attempt - 1, None)


async def cancel_cycle(
    db: AsyncSession, clock: Clock, agent: Agent, cycle_id: uuid.UUID, actor: str
) -> SleepCycle:
    """Cancel a queued cycle at once, or ask a running one to stop before its next stage."""
    job = await db.scalar(
        select(ConsolidationJob)
        .join(SleepCycle, SleepCycle.id == ConsolidationJob.cycle_id)
        .where(ConsolidationJob.cycle_id == cycle_id, SleepCycle.agent_id == agent.id)
        .with_for_update(of=ConsolidationJob)
    )
    cycle = await db.scalar(
        select(SleepCycle)
        .where(SleepCycle.id == cycle_id, SleepCycle.agent_id == agent.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if cycle is None or job is None:
        raise NotFoundError("Sleep cycle not found")
    if cycle.status not in ACTIVE:
        raise ConflictError(f"The cycle is already {cycle.status}")
    cycle.cancel_requested = True
    if cycle.status is CycleStatus.PENDING:
        cycle.status = job.status = CycleStatus.CANCELLED
        cycle.finished_at = clock.now()
        CYCLES.labels(CycleStatus.CANCELLED).inc()
    record_audit(
        db,
        clock,
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        actor=actor,
        action="sleep.cancel_requested",
        target_type="sleep_cycle",
        target_id=cycle_id,
    )
    return cycle


async def _requeue(
    db: AsyncSession, lease: Lease, delay: timedelta, attempts: int, error: str | None
) -> None:
    await db.execute(
        update(ConsolidationJob)
        .where(ConsolidationJob.id == lease.job_id)
        .values(
            status=CycleStatus.PENDING,
            attempts=attempts,
            available_at=func.now() + delay,
            lease_token=None,
            lease_expires_at=None,
            last_error=error,
        )
    )
    await _set_target(db, lease, CycleStatus.PENDING)


async def _finish(db: AsyncSession, lease: Lease, status: CycleStatus, error: str | None) -> None:
    await db.execute(
        update(ConsolidationJob)
        .where(ConsolidationJob.id == lease.job_id)
        .values(status=status, lease_token=None, lease_expires_at=None, last_error=error)
    )
    await _set_target(db, lease, status, error)
    if lease.type is JobType.SLEEP:
        CYCLES.labels(status).inc()


async def _set_target(db: AsyncSession, lease: Lease, status: CycleStatus, error: str | None = None) -> None:
    """Keep the cycle or evaluation row in step with its job, in the same transaction."""
    values: dict[str, object] = {"status": status}
    if status not in ACTIVE:
        values["finished_at"] = func.now()
    if lease.type is JobType.EVALUATION:
        await db.execute(
            update(Evaluation).where(Evaluation.id == lease.target_id).values(error=error, **values)
        )
        return
    if status is CycleStatus.RUNNING:
        values |= {"attempt": lease.attempt, "started_at": func.coalesce(SleepCycle.started_at, func.now())}
    else:
        values["current_stage"] = None
    await db.execute(update(SleepCycle).where(SleepCycle.id == lease.target_id).values(**values))
