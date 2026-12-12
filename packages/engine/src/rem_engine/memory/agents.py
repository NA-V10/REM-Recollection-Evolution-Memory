"""Agents and their configuration. This is where tenant isolation is resolved."""

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import AgentConfig
from rem_engine.core.errors import NotFoundError, PermissionDeniedError
from rem_engine.core.models import Agent, AgentConfiguration
from rem_engine.governance.audit import record_audit
from rem_engine.governance.auth import Principal


async def resolve_agent(db: AsyncSession, principal: Principal, slug: str, *, create: bool = False) -> Agent:
    """Find an agent inside the caller's tenant, optionally creating it on first use."""
    query = select(Agent).where(Agent.tenant_id == principal.tenant_id, Agent.slug == slug)
    agent = await db.scalar(query)
    if agent is None and create and principal.agent_id is None:
        await db.execute(
            insert(Agent)
            .values(id=uuid.uuid4(), tenant_id=principal.tenant_id, slug=slug, name=slug)
            .on_conflict_do_nothing()
        )
        agent = await db.scalar(query)
    if principal.agent_id is not None and (agent is None or agent.id != principal.agent_id):
        raise PermissionDeniedError("This API key is bound to a different agent")
    if agent is None:
        raise NotFoundError(f"Agent '{slug}' does not exist")
    return agent


async def get_config(db: AsyncSession, agent_id: uuid.UUID) -> AgentConfig:
    stored = await db.scalar(select(AgentConfiguration.config).where(AgentConfiguration.agent_id == agent_id))
    return AgentConfig.model_validate(stored or {})


async def set_config(db: AsyncSession, clock: Clock, agent: Agent, config: AgentConfig, actor: str) -> None:
    before = (await get_config(db, agent.id)).model_dump(mode="json")
    after = config.model_dump(mode="json")
    now = clock.now()
    statement = insert(AgentConfiguration).values(agent_id=agent.id, config=after, version=1, updated_at=now)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=["agent_id"],
            set_={"config": after, "version": AgentConfiguration.version + 1, "updated_at": now},
        )
    )
    changed = {k: v for k, v in after.items() if before[k] != v}
    record_audit(
        db,
        clock,
        tenant_id=agent.tenant_id,
        agent_id=agent.id,
        actor=actor,
        action="config.updated",
        target_type="agent",
        target_id=agent.id,
        changed=changed,
    )
