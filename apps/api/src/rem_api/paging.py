"""Keyset pagination. Cursors stay correct while rows are being added."""

import base64
import binascii
import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from rem_engine.core.errors import ValidationFailedError

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=300, description="next_cursor of the previous page")]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


async def paginate(
    db: AsyncSession,
    query: Select[Any],
    time: InstrumentedAttribute[datetime],
    key: InstrumentedAttribute[uuid.UUID],
    limit: int,
    cursor: str | None,
) -> tuple[list[Any], str | None]:
    """Newest first. Returns the rows and the cursor of the next page."""
    if cursor:
        query = query.where(tuple_(time, key) < tuple_(*_decode(cursor)))
    rows = list(await db.scalars(query.order_by(time.desc(), key.desc()).limit(limit + 1)))
    if len(rows) <= limit:
        return rows, None
    last = rows[limit - 1]
    token = json.dumps([getattr(last, time.key).isoformat(), str(getattr(last, key.key))])
    return rows[:limit], base64.urlsafe_b64encode(token.encode()).decode()


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        when, identifier = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(when), uuid.UUID(identifier)
    except (ValueError, TypeError, AttributeError, binascii.Error) as exc:
        raise ValidationFailedError("Invalid cursor") from exc
