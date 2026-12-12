"""Experience ingestion and browsing."""

import uuid
from collections.abc import Iterable

from fastapi import APIRouter, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rem_api.deps import AgentDep, Db, StateDep, WritableAgent, Writer
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import BatchIn, BatchOut, ExperienceOut, IngestOut
from rem_engine.core.enums import EventType, Outcome
from rem_engine.core.models import Agent, Experience, Session
from rem_engine.memory.agents import get_config
from rem_engine.memory.collector import ExperienceCollector, ExperienceIn

router = APIRouter(tags=["experiences"])


async def experiences_out(db: AsyncSession, rows: Iterable[Experience]) -> dict[uuid.UUID, ExperienceOut]:
    rows = list(rows)
    found = await db.execute(
        select(Session.id, Session.external_id).where(Session.id.in_({x.session_id for x in rows}))
    )
    names = {i: external for i, external in found}
    copied = set(ExperienceOut.model_fields) - {"session_id", "metadata"}
    return {
        x.id: ExperienceOut(
            session_id=names[x.session_id], metadata=x.meta, **{n: getattr(x, n) for n in copied}
        )
        for x in rows
    }


async def _ingest(
    db: AsyncSession, state: StateDep, agent: Agent, actor: str, items: list[ExperienceIn]
) -> BatchOut:
    collector = ExperienceCollector(
        db, state.clock, state.embedder, agent, await get_config(db, agent.id), actor
    )
    results = await collector.ingest(items)
    shown = await experiences_out(db, {r.experience.id: r.experience for r in results}.values())
    duplicates = sum(r.duplicate for r in results)
    return BatchOut(
        stored=len(results) - duplicates,
        duplicates=duplicates,
        results=[IngestOut(experience=shown[r.experience.id], duplicate=r.duplicate) for r in results],
    )


@router.post("/experiences", status_code=status.HTTP_201_CREATED)
async def add_experience(
    body: ExperienceIn, response: Response, db: Db, state: StateDep, agent: WritableAgent, principal: Writer
) -> IngestOut:
    """Store one experience. A re-delivered event returns the stored one with status 200."""
    result = (await _ingest(db, state, agent, principal.actor, [body])).results[0]
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    return result


@router.post("/experiences/batch", status_code=status.HTTP_201_CREATED)
async def add_experiences(
    body: BatchIn, db: Db, state: StateDep, agent: WritableAgent, principal: Writer
) -> BatchOut:
    """Store up to 500 experiences atomically."""
    return await _ingest(db, state, agent, principal.actor, body.experiences)


@router.get("/experiences")
async def list_experiences(
    db: Db,
    agent: AgentDep,
    session_id: str | None = None,
    event_type: EventType | None = None,
    outcome: Outcome | None = None,
    consolidated: bool | None = None,
    limit: Limit = 50,
    cursor: Cursor = None,
) -> Page[ExperienceOut]:
    query = select(Experience).where(Experience.agent_id == agent.id)
    if session_id is not None:
        query = query.join(Session, Session.id == Experience.session_id).where(
            Session.external_id == session_id
        )
    if event_type:
        query = query.where(Experience.event_type == event_type)
    if outcome:
        query = query.where(Experience.outcome == outcome)
    if consolidated is not None:
        done = Experience.consolidated_at.is_not(None)
        query = query.where(done if consolidated else ~done)
    rows, following = await paginate(db, query, Experience.occurred_at, Experience.id, limit, cursor)
    shown = await experiences_out(db, rows)
    return Page(items=[shown[x.id] for x in rows], next_cursor=following)
