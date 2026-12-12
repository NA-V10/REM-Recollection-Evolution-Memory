"""Request dependencies. ``agent`` is the only way a route obtains an agent, so isolation lives here."""

from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query, Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from rem_api.limits import RateLimiter
from rem_engine.core.clock import Clock
from rem_engine.core.config import Settings
from rem_engine.core.db import SessionFactory
from rem_engine.core.enums import Role
from rem_engine.core.errors import AuthenticationError, ValidationFailedError
from rem_engine.core.models import Agent
from rem_engine.governance.auth import Principal, authenticate, hash_key
from rem_engine.memory.agents import resolve_agent
from rem_engine.memory.providers import Embedder

_FAILED_LOGINS_PER_MINUTE = 30


@dataclass
class State:
    """Process-wide services, created at startup."""

    settings: Settings
    engine: AsyncEngine
    sessions: SessionFactory
    clock: Clock
    embedder: Embedder
    limiter: RateLimiter


def get_state(request: Request) -> State:
    state: State = request.app.state.rem
    return state


StateDep = Annotated[State, Depends(get_state)]


async def get_db(state: StateDep) -> AsyncIterator[AsyncSession]:
    """One transaction per request, committed before the response is sent."""
    async with state.sessions.begin() as db:
        yield db


Db = Annotated[AsyncSession, Depends(get_db, scope="function")]

_bearer = HTTPBearer(auto_error=False)
_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def get_principal(
    request: Request,
    state: StateDep,
    db: Db,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    header: Annotated[str | None, Security(_header)],
) -> Principal:
    key = bearer.credentials if bearer else header
    limit = state.settings.rate_limit_per_minute
    if limit and key:
        await state.limiter.hit(f"key:{hash_key(key)[:24]}", limit)
    try:
        return await authenticate(db, key)
    except AuthenticationError:
        if limit:
            host = request.client.host if request.client else "unknown"
            await state.limiter.hit(f"failed:{host}", _FAILED_LOGINS_PER_MINUTE)
        raise


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require(role: Role) -> Callable[..., Coroutine[Any, Any, Principal]]:
    async def check(principal: PrincipalDep) -> Principal:
        principal.require(role)
        return principal

    return check


Admin = Annotated[Principal, Depends(require(Role.ADMIN))]
Writer = Annotated[Principal, Depends(require(Role.AGENT))]

AgentParam = Annotated[
    str | None,
    Query(
        alias="agent_id",
        min_length=1,
        max_length=200,
        description="Agent name. Optional for keys bound to one agent.",
    ),
]


async def _agent(db: AsyncSession, principal: Principal, slug: str | None, *, create: bool) -> Agent:
    if slug is not None:
        return await resolve_agent(db, principal, slug, create=create)
    if principal.agent_id is None:
        raise ValidationFailedError("The agent_id query parameter is required")
    return (await db.scalars(select(Agent).where(Agent.id == principal.agent_id))).one()


async def get_agent(db: Db, principal: PrincipalDep, agent_id: AgentParam = None) -> Agent:
    return await _agent(db, principal, agent_id, create=False)


async def get_or_create_agent(db: Db, principal: Writer, agent_id: AgentParam = None) -> Agent:
    return await _agent(db, principal, agent_id, create=True)


AgentDep = Annotated[Agent, Depends(get_agent)]
WritableAgent = Annotated[Agent, Depends(get_or_create_agent)]
