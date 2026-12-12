"""Runs scenarios against real REM services and a real database, with a simulated clock."""

import random
import statistics
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import ManualClock
from rem_engine.core.config import AgentConfig, Settings
from rem_engine.core.db import SessionFactory
from rem_engine.core.enums import EventType, JobType, MemoryState, Outcome, SleepTrigger
from rem_engine.core.models import Agent, Memory
from rem_engine.evaluation.agent import ContextItem, Reader, answer_fact, choose_approach
from rem_engine.evaluation.configurations import BenchConfiguration
from rem_engine.evaluation.scenario import Scenario, ScenarioSession, Task
from rem_engine.memory.agents import set_config
from rem_engine.memory.collector import ExperienceCollector, ExperienceIn
from rem_engine.memory.providers import Embedder
from rem_engine.retrieval.engine import RetrievalEngine, Scored
from rem_engine.sleep import jobs
from rem_engine.sleep.engine import SleepEngine
from rem_engine.sleep.reflection import Reflector


class TaskRecord:
    def __init__(self, task: Task, success: bool) -> None:
        self.task, self.success = task, success
        self.tokens = 0
        self.precision: float | None = None
        self.recall: float | None = None
        self.stale_answers = 0
        self.answers = 0
        self.could_repeat = False
        self.repeated_mistake = False


class ScenarioRun:
    """One configuration living through one scenario."""

    def __init__(
        self,
        sessions: SessionFactory,
        settings: Settings,
        tenant_id: uuid.UUID,
        configuration: BenchConfiguration,
        scenario: Scenario,
        embedder: Embedder,
        reflector: Reflector | None,
        *,
        top_k: int,
        token_budget: int,
        reader: Reader,
    ) -> None:
        self.db, self.tenant_id, self.configuration, self.scenario = (
            sessions,
            tenant_id,
            configuration,
            scenario,
        )
        self.embedder, self.top_k, self.token_budget, self.reader = embedder, top_k, token_budget, reader
        self.clock = ManualClock(datetime(2026, 1, 1, 9, tzinfo=UTC))
        self.config: AgentConfig = configuration.agent_config()
        self.sleeper = SleepEngine(sessions, self.clock, embedder, settings, reflector)
        self.gold: dict[uuid.UUID, str] = {}  # experience → what it is about
        self.failed: dict[str, set[str]] = {}
        self.records: list[TaskRecord] = []
        self.gains: list[float] = []
        self.sleeps: list[dict[str, Any]] = []
        self.growth: list[int] = []

    async def run(self) -> dict[str, Any]:
        async with self.db.begin() as db:
            self.agent = Agent(
                tenant_id=self.tenant_id,
                slug=f"bench-{self.configuration.name}-{self.scenario.seed}-{uuid.uuid4().hex[:8]}",
                name="REM Bench",
                created_at=self.clock.now(),
            )
            db.add(self.agent)
            await db.flush()
            await set_config(db, self.clock, self.agent, self.config, "bench")
        try:
            for session in self.scenario.sessions:
                await self._live_through(session)
            return await self._metrics()
        finally:
            async with self.db.begin() as db:
                await db.delete(await db.get_one(Agent, self.agent.id))

    async def _live_through(self, session: ScenarioSession) -> None:
        if self.configuration.memory:
            await self._remember(
                [
                    (
                        ExperienceIn(
                            session_id=session.id,
                            event_type=e.event_type,
                            content=e.content,
                            source=e.source,
                        ),
                        e.key,
                    )
                    for e in session.events
                ]
            )
        self.clock.advance(hours=1)
        for task in session.tasks:
            self.records.append(await self._attempt(session, task))
            self.clock.advance(minutes=10)
        if self.configuration.sleeps:
            before = await self._probe(session)
            self.sleeps.append(await self._sleep())
            self.gains.append(await self._probe(session) - before)
        if self.configuration.memory:
            async with self.db() as db:
                self.growth.append((await self._storage(db))[0])
        self.clock.advance(hours=23)

    async def _remember(self, items: list[tuple[ExperienceIn, str | None]]) -> None:
        async with self.db.begin() as db:
            agent = await db.get_one(Agent, self.agent.id)
            collector = ExperienceCollector(db, self.clock, self.embedder, agent, self.config, "bench")
            results = await collector.ingest([i for i, _ in items])
        for result, (_, key) in zip(results, items, strict=True):
            if key:
                self.gold[result.experience.id] = key

    async def _recall(self, query: str, *, frozen: bool) -> list[Scored]:
        """The best memories that fit the token budget."""
        if not self.configuration.memory:
            return []
        async with self.db.begin() as db:
            engine = RetrievalEngine(db, self.clock, self.embedder, self.agent.id)
            found = await engine.recall(
                query, self.config.retrieval, limit=self.top_k, record_access=not frozen
            )
        chosen, used = [], 0
        for item in found.items:
            if used + item.memory.token_count <= self.token_budget:
                chosen.append(item)
                used += item.memory.token_count
        return chosen

    async def _attempt(self, session: ScenarioSession, task: Task, *, frozen: bool = False) -> TaskRecord:
        if task.kind == "procedure":
            return await self._attempt_procedure(session, task, frozen=frozen)
        record = TaskRecord(task, True)
        precisions, recalls = [], []
        for q in task.questions:
            items = await self._recall(f"What is the {q.attribute} of {q.service}?", frozen=frozen)
            answer = answer_fact(q, _context(items), self.reader)
            truth = session.facts[q.key]
            record.success &= answer == truth
            record.answers += answer is not None
            record.stale_answers += answer is not None and answer != truth
            record.tokens += sum(i.memory.token_count for i in items)
            relevant = [i for i in items if self._is_about(i, q.key)]
            precisions.append(len(relevant) / len(items) if items else 0.0)
            recalls.append(float(any(truth in i.memory.content.lower() for i in relevant)))
        if self.configuration.memory:
            record.precision, record.recall = statistics.fmean(precisions), statistics.fmean(recalls)
        return record

    async def _attempt_procedure(self, session: ScenarioSession, task: Task, *, frozen: bool) -> TaskRecord:
        name = task.procedure or ""
        items = await self._recall(f"Which approach works for task '{name}'?", frozen=frozen)
        # The same seed for every configuration, so exploration luck does not differ between them.
        rng = random.Random(f"{self.scenario.seed}:{task.id}")  # noqa: S311
        approach = choose_approach(task, _context(items), rng)
        success = session.procedures[name] == approach
        record = TaskRecord(task, success)
        record.tokens = sum(i.memory.token_count for i in items)
        failed = self.failed.setdefault(name, set())
        if self.configuration.memory and items and name in self.gold.values():
            record.precision = sum(self._is_about(i, name) for i in items) / len(items)
        if frozen:
            return record
        record.could_repeat = bool(failed)
        record.repeated_mistake = not success and approach in failed
        if not success:
            failed.add(approach)
        if self.configuration.memory:
            result = "succeeded" if success else f"failed because {task.why}"
            item = ExperienceIn(
                session_id=session.id,
                event_type=EventType.TASK_OUTCOME,
                content=f"Approach '{approach}' {result}, for task '{name}'.",
                task=name,
                approach=approach,
                outcome=Outcome.SUCCESS if success else Outcome.FAILURE,
            )
            await self._remember([(item, name)])
        return record

    def _is_about(self, item: Scored, key: str) -> bool:
        return any(self.gold.get(e) == key for e in item.evidence)

    async def _probe(self, session: ScenarioSession) -> float:
        """Score every question seen so far without leaving a trace: no writes, no access counts."""
        seen = set(self.gold.values())
        tasks = [
            Task(id=f"probe-{k}", kind="fact", category="probe", questions=[q])
            for k, q in self.scenario.questions.items()
            if k in seen
        ]
        tasks += [
            Task(id=f"probe-{n}", kind="procedure", category="probe", procedure=n, approaches=a)
            for n, a in self.scenario.approaches.items()
            if n in seen
        ]
        results = [(await self._attempt(session, t, frozen=True)).success for t in tasks]
        return statistics.fmean(results) if results else 0.0

    async def _sleep(self) -> dict[str, Any]:
        async with self.db.begin() as db:
            cycle, _ = await jobs.request_sleep(db, self.clock, self.agent, SleepTrigger.LIFECYCLE, "bench")
            # Claimed in the transaction that creates it, so no production worker can pick it up.
            lease = await jobs.claim(db, JobType.SLEEP, 600, target_id=cycle.id)
        assert lease is not None
        report = await self.sleeper.run(lease)
        metrics: dict[str, Any] = report["metrics"]
        return metrics

    async def _storage(self, db: AsyncSession) -> tuple[int, int]:
        row = (
            await db.execute(
                select(func.count(), func.coalesce(func.sum(Memory.token_count), 0)).where(
                    Memory.agent_id == self.agent.id, Memory.state != MemoryState.ARCHIVED
                )
            )
        ).one()
        return int(row[0]), int(row[1])

    async def _metrics(self) -> dict[str, Any]:
        async with self.db() as db:
            count, tokens = await self._storage(db)
        records = self.records
        categories = sorted({r.task.category for r in records})
        return {
            "task_success": _rate([r.success for r in records]),
            "success_by_category": {
                c: _rate([r.success for r in records if r.task.category == c]) for c in categories
            },
            "retrieval_precision": _mean([r.precision for r in records if r.precision is not None]),
            "retrieval_recall": _mean([r.recall for r in records if r.recall is not None]),
            "repeated_mistake_rate": _rate([r.repeated_mistake for r in records if r.could_repeat]),
            "contradiction_rate": _ratio(
                sum(r.stale_answers for r in records), sum(r.answers for r in records)
            ),
            "context_tokens": _mean([float(r.tokens) for r in records]),
            "active_memories": count,
            "stored_tokens": tokens,
            "storage_growth": self.growth,
            "learning_gain": _mean(self.gains),
            "sleep_latency_ms": _mean([s["duration_ms"] for s in self.sleeps]),
            "sleep_cost_usd": round(sum(s["llm_cost_usd"] for s in self.sleeps), 6) if self.sleeps else None,
            "sleep_llm_tokens": sum(s["llm_tokens"] for s in self.sleeps) if self.sleeps else None,
        }


def _context(items: list[Scored]) -> list[ContextItem]:
    return [ContextItem(i.memory.content, i.memory.observed_at, i.memory.confidence) for i in items]


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def _rate(values: list[bool]) -> float | None:
    return _mean([float(v) for v in values])


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None
