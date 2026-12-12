"""Append-only audit trail. Entries join the caller's transaction, so they cannot drift from the change."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.models import AuditLog


def record_audit(
    db: AsyncSession,
    clock: Clock,
    *,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID | None,
    actor: str,
    action: str,
    target_type: str,
    target_id: object,
    **details: Any,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            agent_id=agent_id,
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            details=details,
            created_at=clock.now(),
        )
    )
