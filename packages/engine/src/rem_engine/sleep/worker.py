"""Background worker: schedules sleep, claims jobs, keeps leases alive and shuts down cleanly."""

import asyncio
import contextlib
import logging
import signal
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from prometheus_client import start_http_server
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import SQLAlchemyError

from rem_engine.core.clock import Clock, SystemClock
from rem_engine.core.config import AgentConfig, Settings, SleepPolicy, get_settings
from rem_engine.core.db import SessionFactory, create_engine, create_session_factory
from rem_engine.core.enums import CycleStatus, JobType, SleepTrigger
from rem_engine.core.errors import CycleCancelledError, LeaseLostError
from rem_engine.core.models import Agent, AgentConfiguration, Experience, SleepCycle
from rem_engine.core.telemetry import configure_telemetry
from rem_engine.memory.providers import Embedder, build_embedder
from rem_engine.sleep import jobs
from rem_engine.sleep.engine import SleepEngine, describe
from rem_engine.sleep.reflection import Reflector

log = logging.getLogger(__name__)

Handler = Callable[[jobs.Lease], Awaitable[Any]]
_FAILURE_PAUSE = timedelta(minutes=15)


class Worker:
    def __init__(
        self,
        sessions: SessionFactory,
        settings: Settings,
        *,
        clock: Clock | None = None,
        embedder: Embedder | None = None,
        reflector: Reflector | None = None,
    ) -> None:
        self.sessions, self.settings = sessions, settings
        self.clock = clock or SystemClock()
        self.embedder = embedder or build_embedder(settings)
        self.engine = SleepEngine(sessions, self.clock, self.embedder, settings, reflector)
        self.stopping = asyncio.Event()

    async def run_once(self, type_: JobType = JobType.SLEEP) -> bool:
        """Claim and execute at most one job. Returns whether there was one."""
        async with self.sessions.begin() as db:
            lease = await jobs.claim(db, type_, self.settings.job_lease_seconds)
        if lease is None:
            return False
        await self.execute(lease)
        return True

    async def execute(self, lease: jobs.Lease) -> None:
        work = asyncio.ensure_future(self._handler(lease.type)(lease))
        beat = asyncio.create_task(self._keep_alive(lease))
        try:
            await asyncio.wait({work, beat}, return_when=asyncio.FIRST_COMPLETED)
            if not work.done():
                await _stop(work)
                beat.result()  # raises the reason the lease was lost
            work.result()
        except CycleCancelledError:
            async with self.sessions.begin() as db:
                await jobs.mark_cancelled(db, lease)
        except LeaseLostError:
            log.warning("lease_lost", extra={"job_id": str(lease.job_id)})
        except asyncio.CancelledError:
            await _stop(work)
            with contextlib.suppress(LeaseLostError):  # it may have committed just before the signal
                async with self.sessions.begin() as db:
                    await jobs.release(db, lease)
            raise
        except Exception as exc:
            log.exception("job_failed", extra={"job_id": str(lease.job_id), "attempt": lease.attempt})
            await self._record_failure(lease, describe(exc))
        finally:
            beat.cancel()

    async def _record_failure(self, lease: jobs.Lease, error: str) -> None:
        try:
            async with self.sessions.begin() as db:
                retrying = await jobs.fail(db, lease, error)
                if lease.type is JobType.SLEEP:
                    cycle = (
                        await db.scalars(select(SleepCycle).where(SleepCycle.id == lease.target_id))
                    ).one()
                    entry = {"attempt": lease.attempt, "error": error, "retrying": retrying}
                    cycle.errors = [*cycle.errors, entry]
        except LeaseLostError:
            log.warning("lease_lost", extra={"job_id": str(lease.job_id)})

    async def _keep_alive(self, lease: jobs.Lease) -> None:
        failures = 0
        while True:
            await asyncio.sleep(self.settings.job_lease_seconds / 3)
            try:
                async with self.sessions.begin() as db:
                    await jobs.heartbeat(db, lease, self.settings.job_lease_seconds)
                failures = 0
            except (SQLAlchemyError, OSError):
                failures += 1
                if failures >= 3:
                    raise LeaseLostError("The database is unreachable") from None

    def _handler(self, type_: JobType) -> Handler:
        if type_ is JobType.SLEEP:
            return self.engine.run
        from rem_engine.evaluation.service import run_evaluation_job  # that module depends on this one

        return lambda lease: run_evaluation_job(self.sessions, self.settings, lease)

    async def schedule_due(self) -> int:
        """Queue a cycle for every agent whose configuration says it is time."""
        now, queued = self.clock.now(), 0
        async with self.sessions() as db:
            pending = (
                select(Experience.agent_id, func.count().label("n"))
                .where(Experience.consolidated_at.is_(None), Experience.suspicious.is_(False))
                .group_by(Experience.agent_id)
                .subquery()
            )
            latest = (
                select(SleepCycle.agent_id, SleepCycle.status, SleepCycle.requested_at)
                .ext(distinct_on(SleepCycle.agent_id))
                .order_by(SleepCycle.agent_id, SleepCycle.requested_at.desc())
                .subquery()
            )
            rows = (
                await db.execute(
                    select(
                        Agent,
                        AgentConfiguration.config,
                        func.coalesce(pending.c.n, 0),
                        latest.c.status,
                        latest.c.requested_at,
                    )
                    .outerjoin(AgentConfiguration, AgentConfiguration.agent_id == Agent.id)
                    .outerjoin(pending, pending.c.agent_id == Agent.id)
                    .outerjoin(latest, latest.c.agent_id == Agent.id)
                )
            ).all()
        for agent, stored, count, status, last in rows:
            policy = AgentConfig.model_validate(stored or {}).sleep
            if status in jobs.ACTIVE:
                continue
            if status == CycleStatus.FAILED and last and now - last < _FAILURE_PAUSE:
                continue  # do not hammer a failing provider
            trigger = due_trigger(policy, count, agent.last_active_at, last or agent.created_at, now)
            if trigger is None:
                continue
            async with self.sessions.begin() as db:
                _, created = await jobs.request_sleep(
                    db, self.clock, agent, trigger, "scheduler", max_attempts=policy.max_attempts
                )
            queued += created
        return queued

    async def run_forever(self) -> None:
        """Run until ``stopping`` is set. Evaluations have their own lane so they never delay sleep."""
        tasks = [
            asyncio.create_task(self._lane(JobType.SLEEP)),
            asyncio.create_task(self._lane(JobType.EVALUATION)),
            asyncio.create_task(self._scheduler()),
        ]
        await self.stopping.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _lane(self, type_: JobType) -> None:
        while True:
            try:
                busy = await self.run_once(type_)
            except (SQLAlchemyError, OSError):
                log.exception("worker_database_error")
                busy = False
            if not busy:
                await asyncio.sleep(self.settings.worker_poll_seconds)

    async def _scheduler(self) -> None:
        while True:
            try:
                await self.schedule_due()
            except (SQLAlchemyError, OSError):
                log.exception("scheduler_database_error")
            await asyncio.sleep(self.settings.scheduler_interval_seconds)


def due_trigger(
    policy: SleepPolicy, pending: int, last_active: datetime | None, last_sleep: datetime, now: datetime
) -> SleepTrigger | None:
    """Decide whether an agent should sleep now. Threshold wins over idleness, idleness over schedule."""
    if not policy.enabled:
        return None
    if policy.experience_threshold and pending >= policy.experience_threshold:
        return SleepTrigger.THRESHOLD
    idle_for = now - last_active if last_active else timedelta(0)
    if policy.idle_minutes and pending and idle_for >= timedelta(minutes=policy.idle_minutes):
        return SleepTrigger.IDLE
    if policy.interval_minutes and now - last_sleep >= timedelta(minutes=policy.interval_minutes):
        return SleepTrigger.SCHEDULE
    return None


async def _stop(task: "asyncio.Future[Any]") -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _main() -> None:
    settings = get_settings()
    configure_telemetry(settings, "rem-worker")
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port)
    engine = create_engine(settings.database_url, settings.db_pool_size)
    worker = Worker(create_session_factory(engine), settings)
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(name, worker.stopping.set)
        except NotImplementedError:  # Windows
            signal.signal(name, lambda *_: loop.call_soon_threadsafe(worker.stopping.set))
    log.info("worker_started")
    await worker.run_forever()
    await engine.dispose()
    log.info("worker_stopped")


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
