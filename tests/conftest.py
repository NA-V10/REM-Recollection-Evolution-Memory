"""Fixtures. Database tests need PostgreSQL with pgvector:

REM_TEST_DATABASE_URL=postgresql+asyncpg://rem:rem@localhost:5432/rem_test

The named database is created if missing and its schema is dropped on every run.
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from rem_engine.core.clock import ManualClock
from rem_engine.core.config import AgentConfig, Settings
from rem_engine.core.db import SessionFactory, create_engine, create_session_factory
from rem_engine.core.enums import EventType, MemoryState, MemoryType, Outcome, SleepTrigger
from rem_engine.core.models import Agent, ConsolidationJob, Memory, SleepCycle, Tenant
from rem_engine.memory.agents import get_config, set_config
from rem_engine.memory.collector import ExperienceCollector, ExperienceIn, IngestResult
from rem_engine.memory.providers import HashingEmbedder
from rem_engine.retrieval.engine import RecallResult, RetrievalEngine
from rem_engine.sleep import jobs
from rem_engine.sleep.worker import Worker

ROOT = Path(__file__).parent.parent
URL = os.environ.get("REM_TEST_DATABASE_URL", "postgresql+asyncpg://rem:rem@127.0.0.1:55432/rem_test")


@pytest.fixture(scope="session")
async def database() -> str:
    url = make_url(URL)
    assert url.database and "test" in url.database, "refusing to reset a database not named *test*"
    admin = await asyncpg.connect(
        user=url.username, password=url.password, host=url.host, port=url.port, database="postgres"
    )
    await admin.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{url.database}"')
    await admin.close()
    config = Config(ROOT / "alembic.ini")
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", URL)
    import asyncio

    await asyncio.to_thread(command.upgrade, config, "head")
    return URL


@pytest.fixture(scope="session")
async def sessions(database: str) -> AsyncIterator[SessionFactory]:
    engine = create_engine(database)
    yield create_session_factory(engine)
    await engine.dispose()


class Lab:
    """One isolated agent with a controllable clock."""

    def __init__(
        self, sessions: SessionFactory, agent: Agent, clock: ManualClock, settings: Settings
    ) -> None:
        self.sessions, self.agent, self.clock, self.settings = sessions, agent, clock, settings
        self.embedder: Any = HashingEmbedder()
        self.worker = Worker(sessions, settings, clock=clock, embedder=self.embedder)

    async def configure(self, **sections: dict[str, Any]) -> None:
        async with self.sessions.begin() as db:
            data = (await get_config(db, self.agent.id)).model_dump()
            for name, values in sections.items():
                data[name] |= values
            await set_config(db, self.clock, self.agent, AgentConfig.model_validate(data), "test")

    async def experience(
        self,
        content: str,
        session: str = "s1",
        event: EventType = EventType.OBSERVATION,
        source: str = "agent",
        **fields: Any,
    ) -> IngestResult:
        item = ExperienceIn(session_id=session, event_type=event, content=content, source=source, **fields)
        return (await self.ingest([item]))[0]

    async def ingest(self, items: list[ExperienceIn]) -> list[IngestResult]:
        async with self.sessions.begin() as db:
            agent = await db.get_one(Agent, self.agent.id)
            config = await get_config(db, agent.id)
            collector = ExperienceCollector(db, self.clock, self.embedder, agent, config, "test")
            results = await collector.ingest(items)
        self.clock.advance(minutes=1)
        return results

    async def attempt(self, task: str, approach: str, ok: bool, session: str) -> IngestResult:
        verb = "succeeded" if ok else "failed"
        return await self.experience(
            f"Approach '{approach}' {verb} for task '{task}'.",
            session,
            EventType.TASK_OUTCOME,
            task=task,
            approach=approach,
            outcome=Outcome.SUCCESS if ok else Outcome.FAILURE,
        )

    async def request(self, **kwargs: Any) -> tuple[SleepCycle, bool]:
        async with self.sessions.begin() as db:
            return await jobs.request_sleep(db, self.clock, self.agent, SleepTrigger.MANUAL, "test", **kwargs)

    async def cycle(self, cycle_id: uuid.UUID) -> SleepCycle:
        async with self.sessions() as db:
            return await db.get_one(SleepCycle, cycle_id)

    async def sleep(self) -> dict[str, Any]:
        """Run a full cycle and return its report."""
        cycle, _ = await self.request()
        assert await self.worker.run_once()
        done = await self.cycle(cycle.id)
        assert done.status == "completed", done.errors
        assert done.report is not None
        self.clock.advance(minutes=1)
        return done.report

    async def memories(self, *types: MemoryType, archived: bool = False) -> list[Memory]:
        async with self.sessions() as db:
            query = select(Memory).where(Memory.agent_id == self.agent.id)
            if types:
                query = query.where(Memory.type.in_(types))
            if not archived:
                query = query.where(Memory.state != MemoryState.ARCHIVED)
            return list(await db.scalars(query.order_by(Memory.created_at, Memory.content)))

    async def recall(self, query: str, limit: int = 5, filters: Any = None, **policy: Any) -> RecallResult:
        async with self.sessions.begin() as db:
            config = await get_config(db, self.agent.id)
            engine = RetrievalEngine(db, self.clock, self.embedder, self.agent.id)
            return await engine.recall(
                query, config.retrieval.model_copy(update=policy), limit=limit, filters=filters
            )


@pytest.fixture
async def make_lab(sessions: SessionFactory) -> Any:
    async with sessions.begin() as db:
        await db.execute(delete(ConsolidationJob))  # the queue is global; start each test with an empty one

    async def make(tenant_id: uuid.UUID | None = None) -> Lab:
        clock = ManualClock(datetime(2026, 1, 1, tzinfo=UTC))
        settings = Settings(_env_file=None, database_url=URL, job_lease_seconds=3)
        async with sessions.begin() as db:
            if tenant_id is None:
                tenant = Tenant(name=f"t-{uuid.uuid4()}")
                db.add(tenant)
                await db.flush()
                tenant_id = tenant.id
            agent = Agent(tenant_id=tenant_id, slug=f"a-{uuid.uuid4()}", name="test", created_at=clock.now())
            db.add(agent)
        return Lab(sessions, agent, clock, settings)

    return make


@pytest.fixture
async def lab(make_lab: Any) -> Lab:
    return await make_lab()
