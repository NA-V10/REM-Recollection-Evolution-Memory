"""Agents, sessions, configuration and API keys."""

import uuid
from typing import Any

from fastapi import APIRouter, status
from pydantic import ValidationError
from sqlalchemy import select

from rem_api.deps import Admin, AgentDep, Db, PrincipalDep, StateDep, WritableAgent, Writer
from rem_api.paging import Cursor, Limit, Page, paginate
from rem_api.schemas import AgentIn, AgentOut, ConfigOut, KeyIn, KeyOut, SessionEnd, SessionIn, SessionOut
from rem_engine.core.config import AgentConfig
from rem_engine.core.enums import SleepTrigger
from rem_engine.core.errors import NotFoundError, ValidationFailedError
from rem_engine.core.models import Agent, AgentConfiguration, ApiKey, Session
from rem_engine.governance.audit import record_audit
from rem_engine.governance.auth import create_api_key
from rem_engine.memory.agents import get_config, resolve_agent, set_config
from rem_engine.memory.collector import ExperienceCollector
from rem_engine.sleep.jobs import request_sleep

router = APIRouter()


def _agent_out(a: Agent) -> AgentOut:
    return AgentOut(agent_id=a.slug, name=a.name, created_at=a.created_at, last_active_at=a.last_active_at)


@router.post("/agents", status_code=status.HTTP_201_CREATED, tags=["agents"])
async def create_agent(body: AgentIn, db: Db, principal: Writer) -> AgentOut:
    """Create an agent. Repeating the call returns the existing one."""
    agent = await resolve_agent(db, principal, body.agent_id, create=True)
    if body.name:
        agent.name = body.name
    return _agent_out(agent)


@router.get("/agents", tags=["agents"])
async def list_agents(
    db: Db, principal: PrincipalDep, limit: Limit = 50, cursor: Cursor = None
) -> Page[AgentOut]:
    query = select(Agent).where(Agent.tenant_id == principal.tenant_id)
    if principal.agent_id:
        query = query.where(Agent.id == principal.agent_id)
    rows, following = await paginate(db, query, Agent.created_at, Agent.id, limit, cursor)
    return Page(items=[_agent_out(a) for a in rows], next_cursor=following)


@router.delete("/agents/{slug:path}", status_code=status.HTTP_204_NO_CONTENT, tags=["agents"])
async def delete_agent(slug: str, db: Db, state: StateDep, principal: Admin) -> None:
    """Permanently delete an agent with every experience and memory it owns."""
    agent = await resolve_agent(db, principal, slug)
    record_audit(
        db,
        state.clock,
        tenant_id=principal.tenant_id,
        agent_id=None,
        actor=principal.actor,
        action="agent.deleted",
        target_type="agent",
        target_id=agent.id,
        slug=slug,
    )
    await db.delete(agent)


def _session_out(s: Session, cycle_id: uuid.UUID | None = None) -> SessionOut:
    return SessionOut(
        session_id=s.external_id,
        started_at=s.started_at,
        ended_at=s.ended_at,
        outcome=s.outcome,
        sleep_cycle_id=cycle_id,
    )


@router.post("/sessions", status_code=status.HTTP_201_CREATED, tags=["sessions"])
async def start_session(
    body: SessionIn, db: Db, state: StateDep, agent: WritableAgent, principal: Writer
) -> SessionOut:
    collector = ExperienceCollector(
        db, state.clock, state.embedder, agent, await get_config(db, agent.id), principal.actor
    )
    return _session_out(await collector.ensure_session(body.session_id))


@router.get("/sessions", tags=["sessions"])
async def list_sessions(
    db: Db, agent: AgentDep, limit: Limit = 50, cursor: Cursor = None
) -> Page[SessionOut]:
    query = select(Session).where(Session.agent_id == agent.id)
    rows, following = await paginate(db, query, Session.started_at, Session.id, limit, cursor)
    return Page(items=[_session_out(s) for s in rows], next_cursor=following)


@router.post("/sessions/{session_id:path}/end", tags=["sessions"])
async def end_session(
    session_id: str, body: SessionEnd, db: Db, state: StateDep, agent: WritableAgent, principal: Writer
) -> SessionOut:
    """End a session. Starts a sleep cycle when the agent is configured with ``sleep.on_session_end``."""
    config = await get_config(db, agent.id)
    collector = ExperienceCollector(db, state.clock, state.embedder, agent, config, principal.actor)
    session = await collector.end_session(session_id, body.outcome)
    cycle_id = None
    if config.sleep.enabled and config.sleep.on_session_end:
        cycle, _ = await request_sleep(
            db,
            state.clock,
            agent,
            SleepTrigger.LIFECYCLE,
            principal.actor,
            max_attempts=config.sleep.max_attempts,
        )
        cycle_id = cycle.id
    return _session_out(session, cycle_id)


async def _config_out(db: Db, state: StateDep, agent: Agent) -> ConfigOut:
    version = await db.scalar(
        select(AgentConfiguration.version).where(AgentConfiguration.agent_id == agent.id)
    )
    config = await get_config(db, agent.id)
    llm = config.models.llm_model or state.settings.llm_model
    available = bool(state.settings.llm_base_url and llm)
    return ConfigOut(
        version=version or 0,
        config=config.model_dump(mode="json"),
        models={
            "reflector": "llm" if available and config.models.reflector != "rules" else "rules",
            "llm_model": llm if available else None,
            "embedding_model": state.embedder.name,
        },
    )


@router.get("/config", tags=["configuration"])
async def read_config(db: Db, state: StateDep, agent: AgentDep) -> ConfigOut:
    return await _config_out(db, state, agent)


@router.patch("/config", tags=["configuration"])
async def patch_config(
    body: dict[str, dict[str, Any]], db: Db, state: StateDep, agent: AgentDep, principal: Admin
) -> ConfigOut:
    """Merge the given sections into the agent's configuration."""
    data = (await get_config(db, agent.id)).model_dump()
    for section, values in body.items():
        if section not in data:
            raise ValidationFailedError(f"Unknown configuration section '{section}'")
        data[section] |= values
    try:
        config = AgentConfig.model_validate(data)
    except ValidationError as exc:
        problems = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()]
        raise ValidationFailedError("The configuration is invalid", problems=problems) from exc
    await set_config(db, state.clock, agent, config, principal.actor)
    return await _config_out(db, state, agent)


@router.post("/api-keys", status_code=status.HTTP_201_CREATED, tags=["api keys"])
async def create_key(body: KeyIn, db: Db, state: StateDep, principal: Admin) -> KeyOut:
    """Create a key. The secret is returned once."""
    agent = await resolve_agent(db, principal, body.agent_id, create=True) if body.agent_id else None
    bound = agent.id if agent else principal.agent_id  # a bound admin cannot mint a broader key
    row, plaintext = await create_api_key(db, principal.tenant_id, body.name, body.role, bound)
    await db.refresh(row)
    record_audit(
        db,
        state.clock,
        tenant_id=principal.tenant_id,
        agent_id=bound,
        actor=principal.actor,
        action="api_key.created",
        target_type="api_key",
        target_id=row.id,
        role=body.role,
    )
    return _key_out(row, plaintext)


@router.get("/api-keys", tags=["api keys"])
async def list_keys(db: Db, principal: Admin, limit: Limit = 50, cursor: Cursor = None) -> Page[KeyOut]:
    query = select(ApiKey).where(ApiKey.tenant_id == principal.tenant_id)
    if principal.agent_id:
        query = query.where(ApiKey.agent_id == principal.agent_id)
    rows, following = await paginate(db, query, ApiKey.created_at, ApiKey.id, limit, cursor)
    return Page(items=[_key_out(k) for k in rows], next_cursor=following)


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["api keys"])
async def revoke_key(key_id: uuid.UUID, db: Db, state: StateDep, principal: Admin) -> None:
    query = select(ApiKey).where(ApiKey.id == key_id, ApiKey.tenant_id == principal.tenant_id)
    if principal.agent_id:
        query = query.where(ApiKey.agent_id == principal.agent_id)
    row = await db.scalar(query)
    if row is None:
        raise NotFoundError("API key not found")
    row.revoked_at = row.revoked_at or state.clock.now()
    record_audit(
        db,
        state.clock,
        tenant_id=principal.tenant_id,
        agent_id=row.agent_id,
        actor=principal.actor,
        action="api_key.revoked",
        target_type="api_key",
        target_id=row.id,
    )


def _key_out(k: ApiKey, plaintext: str | None = None) -> KeyOut:
    return KeyOut(
        id=k.id,
        name=k.name,
        role=k.role,
        agent_bound=k.agent_id is not None,
        created_at=k.created_at,
        revoked_at=k.revoked_at,
        key=plaintext,
    )
