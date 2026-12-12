"""API keys. Keys carry 256 random bits, so a plain SHA-256 is a sufficient one-way hash."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.enums import Role
from rem_engine.core.errors import AuthenticationError, PermissionDeniedError
from rem_engine.core.models import ApiKey, Tenant

_RANK = {Role.VIEWER: 0, Role.AGENT: 1, Role.ADMIN: 2}


@dataclass(frozen=True)
class Principal:
    tenant_id: uuid.UUID
    key_id: uuid.UUID
    role: Role
    agent_id: uuid.UUID | None

    @property
    def actor(self) -> str:
        return f"key:{self.key_id}"

    def require(self, role: Role) -> None:
        if _RANK[self.role] < _RANK[role]:
            raise PermissionDeniedError(f"This operation needs the '{role}' role")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def create_api_key(
    db: AsyncSession, tenant_id: uuid.UUID, name: str, role: Role, agent_id: uuid.UUID | None = None
) -> tuple[ApiKey, str]:
    """Create a key. The plaintext is returned once and never stored."""
    plaintext = f"rem_{secrets.token_urlsafe(32)}"
    row = ApiKey(tenant_id=tenant_id, name=name, role=role, agent_id=agent_id, key_hash=hash_key(plaintext))
    db.add(row)
    await db.flush()
    return row, plaintext


async def authenticate(db: AsyncSession, key: str | None) -> Principal:
    if not key:
        raise AuthenticationError("Missing API key")
    row = await db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key(key), ApiKey.revoked_at.is_(None)))
    if row is None:
        raise AuthenticationError("Invalid API key")
    return Principal(tenant_id=row.tenant_id, key_id=row.id, role=row.role, agent_id=row.agent_id)


async def ensure_bootstrap_key(db: AsyncSession, key: str) -> None:
    """Create the default tenant and its admin key from configuration. Safe to repeat."""
    if len(key) < 16:
        raise ValueError("REM_BOOTSTRAP_API_KEY must have at least 16 characters")
    if await db.scalar(select(ApiKey.id).where(ApiKey.key_hash == hash_key(key))):
        return
    tenant = await db.scalar(select(Tenant).where(Tenant.name == "default"))
    if tenant is None:
        tenant = Tenant(name="default")
        db.add(tenant)
        await db.flush()
    db.add(ApiKey(tenant_id=tenant.id, name="bootstrap", role=Role.ADMIN, key_hash=hash_key(key)))
