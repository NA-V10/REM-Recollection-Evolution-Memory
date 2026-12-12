"""Alembic environment. The database URL comes from REM_DATABASE_URL, or from ``-x url=...``."""

import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from rem_engine.core.config import Settings
from rem_engine.core.models import Base


def _url() -> str:
    configured = context.config.get_main_option("sqlalchemy.url")
    return context.get_x_argument(as_dictionary=True).get("url") or configured or Settings().database_url


def _migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_migrate)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_online())
