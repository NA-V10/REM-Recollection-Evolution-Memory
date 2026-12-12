"""Runs one sleep cycle: stages build a plan, one transaction applies it."""

import logging
import time
import traceback
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import Settings
from rem_engine.core.db import SessionFactory
from rem_engine.core.enums import CycleStatus, MemoryState, MemoryType, ProposalStatus
from rem_engine.core.errors import ConflictError, CycleCancelledError, RemError, ValidationFailedError
from rem_engine.core.models import (
    Agent,
    ChangeProposal,
    Experience,
    Memory,
    SleepCycle,
    SleepCycleExperience,
    SleepStageRun,
)
from rem_engine.core.telemetry import STAGE_SECONDS, tracer
from rem_engine.memory.agents import get_config
from rem_engine.memory.providers import Embedder, build_llm
from rem_engine.memory.service import MemoryService
from rem_engine.retrieval.engine import RetrievalEngine
from rem_engine.sleep import jobs, learning, upkeep
from rem_engine.sleep.context import CycleContext
from rem_engine.sleep.plan import ArchiveOp, ReviseOp
from rem_engine.sleep.reflection import LLMReflector, Reflector, RuleReflector

log = logging.getLogger(__name__)

Stage = Callable[[CycleContext], Awaitable[dict[str, Any]]]
STAGES: list[tuple[str, Stage]] = [
    ("select", learning.select_experiences),
    ("replay", learning.replay),
    ("reflect", learning.reflect),
    ("consolidate", learning.consolidate),
    ("reconsolidate", learning.reconsolidate),
    ("mature", learning.mature),
    ("forget", upkeep.forget),
    ("associate", upkeep.associate),
    ("validate", upkeep.validate),
]
_CANARIES = 5


class SleepEngine:
    def __init__(
        self,
        sessions: SessionFactory,
        clock: Clock,
        embedder: Embedder,
        settings: Settings,
        reflector: Reflector | None = None,
    ) -> None:
        self.sessions, self.clock, self.embedder, self.settings = sessions, clock, embedder, settings
        self._reflector = reflector

    async def run(self, lease: jobs.Lease) -> dict[str, Any]:
        """Execute the leased cycle and return its report. Raises if it did not commit."""
        started = time.perf_counter()
        async with self.sessions() as db:
            ctx = await self._open(db, lease)
            # Committing ends the read transaction, so none stays open across stages.
            await db.commit()
            for position, (name, stage) in enumerate(STAGES):
                await self._run_stage(ctx, lease, position, name, stage)
                await db.commit()
        return await self._run_commit(ctx, lease, started)

    async def _open(self, db: AsyncSession, lease: jobs.Lease) -> CycleContext:
        cycle = (await db.scalars(select(SleepCycle).where(SleepCycle.id == lease.target_id))).one()
        agent = (await db.scalars(select(Agent).where(Agent.id == cycle.agent_id))).one()
        config = await get_config(db, agent.id)
        checkpoint = await db.scalar(
            select(SleepStageRun.checkpoint)
            .where(SleepStageRun.cycle_id == cycle.id, SleepStageRun.stage == "reflect")
            .where(SleepStageRun.status == CycleStatus.COMPLETED)
            .order_by(SleepStageRun.attempt.desc())
            .limit(1)
        )
        return CycleContext(
            db=db,
            clock=self.clock,
            agent=agent,
            config=config,
            embedder=self.embedder,
            reflector=self._reflector
            or self._choose_reflector(config.models.reflector, config.models.llm_model),
            cycle_id=cycle.id,
            checkpoint=checkpoint,
        )

    def _choose_reflector(self, kind: str, model: str | None) -> Reflector:
        client = build_llm(self.settings, model) if kind != "rules" else None
        if client is not None:
            return LLMReflector(client)
        if kind == "llm":
            raise ValidationFailedError("The agent requires an LLM reflector, but no LLM is configured")
        return RuleReflector()

    async def _run_stage(
        self, ctx: CycleContext, lease: jobs.Lease, position: int, name: str, stage: Stage
    ) -> None:
        run_id = await self._begin_stage(lease, position, name)
        started = time.perf_counter()
        status, error = CycleStatus.COMPLETED, None
        metrics: dict[str, Any] = {}
        try:
            with tracer.start_as_current_span(f"sleep.{name}") as span:
                span.set_attribute("rem.cycle_id", str(ctx.cycle_id))
                metrics = await stage(ctx)
            ctx.metrics[name] = metrics
        except BaseException as exc:
            status, error = CycleStatus.FAILED, describe(exc)
            raise
        finally:
            elapsed = time.perf_counter() - started
            STAGE_SECONDS.labels(name).observe(elapsed)
            values: dict[str, Any] = {
                "status": status,
                "duration_ms": round(elapsed * 1000, 2),
                "metrics": metrics,
                "error": error,
            }
            if name == "reflect" and status is CycleStatus.COMPLETED:
                values["checkpoint"] = ctx.checkpoint
            async with self.sessions.begin() as db:
                await db.execute(update(SleepStageRun).where(SleepStageRun.id == run_id).values(**values))

    async def _begin_stage(self, lease: jobs.Lease, position: int, name: str) -> uuid.UUID:
        async with self.sessions.begin() as db:
            cancelled = await db.scalar(
                update(SleepCycle)
                .where(SleepCycle.id == lease.target_id)
                .values(current_stage=name)
                .returning(SleepCycle.cancel_requested)
            )
            if cancelled:
                raise CycleCancelledError("Cancelled on request")
            row = {
                "status": CycleStatus.RUNNING,
                "position": position,
                "started_at": self.clock.now(),
                "metrics": {},
            }
            # The row may exist when a graceful shutdown returned the job without counting the attempt.
            run_id: uuid.UUID | None = await db.scalar(
                insert(SleepStageRun)
                .values(id=uuid.uuid4(), cycle_id=lease.target_id, attempt=lease.attempt, stage=name, **row)
                .on_conflict_do_update(index_elements=["cycle_id", "attempt", "stage"], set_=row)
                .returning(SleepStageRun.id)
            )
            assert run_id is not None
            return run_id

    async def _run_commit(self, ctx: CycleContext, lease: jobs.Lease, started: float) -> dict[str, Any]:
        report: dict[str, Any] = {}

        async def stage(_: CycleContext) -> dict[str, Any]:
            nonlocal report
            async with self.sessions.begin() as db:
                await jobs.fence(db, lease)
                if await db.scalar(select(SleepCycle.cancel_requested).where(SleepCycle.id == ctx.cycle_id)):
                    raise CycleCancelledError("Cancelled on request")
                applied = await self._apply(db, ctx)
                lost = await self._check_canaries(db, ctx)
                report = self._report(ctx, applied, lost, time.perf_counter() - started)
                await db.execute(
                    update(SleepCycle)
                    .where(SleepCycle.id == ctx.cycle_id)
                    .values(report=report, metrics=report["metrics"])
                )
                await jobs.complete(db, lease)
            return applied

        await self._run_stage(ctx, lease, len(STAGES), "commit", stage)
        log.info("sleep_cycle_completed", extra={"cycle_id": str(ctx.cycle_id), **report["metrics"]})
        return report

    async def _apply(self, db: AsyncSession, ctx: CycleContext) -> dict[str, Any]:
        """Apply the plan. A memory someone else changed meanwhile is skipped and reported."""
        plan, counts = ctx.plan, Counter[str]()
        service = MemoryService(db, self.clock, ctx.agent, f"sleep:{ctx.cycle_id}", ctx.cycle_id)
        for create in plan.creates:
            await service.create(
                create.memory,
                memory_id=create.memory_id,
                embedding=plan.vectors.get(create.memory_id),
                embedding_model=self.embedder.name,
                reason=create.reason,
                evidence=create.evidence,
            )
            counts["created"] += 1

        skipped: set[uuid.UUID] = set()
        changes: list[ReviseOp | ArchiveOp] = [*plan.revisions, *plan.archives]
        for op in sorted(changes, key=lambda o: str(o.memory_id)):  # one lock order for all writers
            memory = await service.get(op.memory_id, lock=True)
            try:
                if isinstance(op, ReviseOp):
                    await service.revise(
                        memory,
                        op.change,
                        op.reason,
                        expected_version=op.expected_version,
                        embedding=plan.vectors.get(op.memory_id),
                        embedding_model=self.embedder.name,
                        **op.values,
                    )
                    counts["updated"] += 1
                else:
                    await service.archive(memory, op.reason, expected_version=op.expected_version)
                    counts["archived"] += 1
            except ConflictError:
                skipped.add(op.memory_id)
                plan.warnings.append(f"Memory {op.memory_id} changed during sleep; its update was skipped")
        await db.flush()

        for evidence in plan.evidence:
            if evidence.memory_id not in skipped:
                await service.add_evidence(evidence.memory_id, evidence.experience_ids, evidence.stance)
        for link in plan.links:
            await service.link(
                link.source_id,
                link.target_id,
                link.type,
                weight=link.weight,
                basis=link.basis,
                is_hypothesis=link.is_hypothesis,
            )
        counts["linked"] = len(plan.links)
        counts["proposed"] = await self._save_proposals(db, ctx)
        await self._finish_experiences(db, ctx)

        handled = {c.memory_id for c in plan.creates} | {r.memory_id for r in plan.revisions}
        for memory_id, vector in plan.vectors.items():
            if memory_id not in handled:
                await db.execute(
                    update(Memory)
                    .where(
                        Memory.id == memory_id,
                        Memory.agent_id == ctx.agent.id,
                        or_(Memory.embedding_model.is_(None), Memory.embedding_model != self.embedder.name),
                    )
                    .values(embedding=vector, embedding_model=self.embedder.name)
                    .execution_options(synchronize_session=False)
                )
        return {k: counts[k] for k in ("created", "updated", "archived", "linked", "proposed")}

    async def _finish_experiences(self, db: AsyncSession, ctx: CycleContext) -> None:
        if not ctx.experiences:
            return
        await db.execute(
            update(Experience)
            .where(Experience.id.in_([x.id for x in ctx.experiences]))
            .values(consolidated_at=self.clock.now())
        )
        rows = [
            {"cycle_id": ctx.cycle_id, "experience_id": i, "selection_score": s}
            for i, s in ctx.selection_scores.items()
        ]
        await db.execute(insert(SleepCycleExperience).values(rows).on_conflict_do_nothing())

    async def _save_proposals(self, db: AsyncSession, ctx: CycleContext) -> int:
        """Queue changes for approval, refreshing an identical proposal instead of repeating it."""
        saved = 0
        for p in ctx.plan.proposals:
            pending = await db.scalar(
                select(ChangeProposal).where(
                    ChangeProposal.memory_id == p.memory_id,
                    ChangeProposal.status == ProposalStatus.PENDING,
                    ChangeProposal.proposed_claim_value.is_not_distinct_from(p.proposed_claim_value),
                )
            )
            evidence = [str(i) for i in p.evidence_ids]
            if pending:
                pending.evidence_ids = sorted({*pending.evidence_ids, *evidence})
                pending.proposed_content = p.proposed_content
                continue
            db.add(
                ChangeProposal(
                    agent_id=ctx.agent.id,
                    memory_id=p.memory_id,
                    cycle_id=ctx.cycle_id,
                    status=ProposalStatus.PENDING,
                    proposed_content=p.proposed_content,
                    proposed_claim_value=p.proposed_claim_value,
                    evidence_ids=evidence,
                    reason=p.reason,
                    created_at=self.clock.now(),
                )
            )
            await db.flush()
            saved += 1
        return saved

    async def _check_canaries(self, db: AsyncSession, ctx: CycleContext) -> list[str]:
        """Ask for a few stable memories by their own words; they must still be found."""
        await db.flush()
        canaries = (
            await db.scalars(
                select(Memory)
                .where(
                    Memory.agent_id == ctx.agent.id,
                    Memory.state == MemoryState.STABLE,
                    Memory.type != MemoryType.EPISODIC,
                    Memory.embedding.is_not(None),
                )
                .order_by(Memory.updated_at.desc())
                .limit(_CANARIES)
            )
        ).all()
        engine = RetrievalEngine(db, self.clock, self.embedder, ctx.agent.id)
        lost = []
        for memory in canaries:
            result = await engine.recall(memory.content, ctx.config.retrieval, limit=10, record_access=False)
            if memory.id not in {i.memory.id for i in result.items}:
                lost.append(f"Stable memory {memory.id} is no longer found by its own content")
        return lost

    def _report(
        self, ctx: CycleContext, applied: dict[str, Any], lost: list[str], seconds: float
    ) -> dict[str, Any]:
        r = ctx.reflection
        cost = (
            r.input_tokens * self.settings.llm_input_cost_per_mtok
            + r.output_tokens * self.settings.llm_output_cost_per_mtok
        ) / 1e6
        thoughts = [x.model_dump(mode="json", exclude={"lessons", "causes"}) for x in r.reflections]
        return {
            "metrics": {
                "experiences": len(ctx.experiences),
                **applied,
                "duration_ms": round(seconds * 1000, 2),
                "llm_calls": r.calls,
                "llm_tokens": r.input_tokens + r.output_tokens,
                "llm_cost_usd": round(cost, 6),
            },
            "stages": ctx.metrics,
            "reflections": thoughts[:20],
            "rejected": ctx.plan.rejected[:50],
            "warnings": (ctx.plan.warnings + lost)[:50],
        }


def describe(exc: BaseException) -> str:
    """A short, safe error description. Unexpected errors show their type and location only."""
    if isinstance(exc, RemError):
        return f"{exc.code}: {exc.message}"
    frames = traceback.extract_tb(exc.__traceback__)
    where = f" at {frames[-1].name}:{frames[-1].lineno}" if frames else ""
    return f"{type(exc).__name__}{where}"
