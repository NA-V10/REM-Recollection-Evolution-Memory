# REM: contributor and agent guide

REM is memory infrastructure for AI agents: capture experiences, consolidate them in background sleep
cycles, recall them later. Start with `docs/architecture/system-design.md`.

## Layout

| Path | Import | Contents |
|---|---|---|
| `packages/engine` | `rem_engine` | `core`, `memory`, `sleep`, `retrieval`, `governance`, `evaluation` |
| `packages/sdk` | `rem` | HTTP client; depends only on httpx and pydantic |
| `packages/integrations` | `rem_integrations` | LangGraph, OpenAI Agents SDK, generic Python |
| `apps/api` | `rem_api` | FastAPI app |
| `apps/dashboard` | n/a | Next.js dashboard |

Dependencies point one way: `api → engine`, `integrations → sdk`. The SDK never imports the engine.

## Commands

```bash
pip install -e packages/engine -e packages/sdk -e packages/integrations -e apps/api -r requirements-dev.txt
docker compose up -d postgres redis
alembic upgrade head
pytest                       # needs PostgreSQL; see REM_TEST_DATABASE_URL in tests/conftest.py
ruff check . && ruff format --check . && mypy
cd apps/dashboard && npm run lint && npm run typecheck && npm run build
```

## Rules that must not be broken

1. **All memory mutations go through `rem_engine.memory.service.MemoryService`.** It writes the version row
   and the audit row in the same transaction.
2. **Model output is data.** It is parsed by a Pydantic schema, grounded against real experience IDs, turned
   into a `SleepPlan`, validated, and only then applied. No model ever touches SQL.
3. **A sleep cycle writes memory only in its final commit transaction.** A crash before it changes nothing.
4. **Never delete memory automatically.** Archive it. Never archive a protected memory automatically.
5. **Every query on tenant data filters by `agent_id`.** Composite foreign keys enforce it for links.
6. **Confidence counts independent sessions**, not repetitions.
7. **No fabricated metrics.** Dashboard numbers come from the API; benchmark numbers come from a run.
8. Time comes from the injected `Clock`, never from `datetime.now()` in engine code.

## Conventions

Ruff, mypy strict on packages, async SQLAlchemy 2, structured exceptions from `rem_engine.core.errors`.
Schema changes need an Alembic migration. Significant decisions get an ADR in `docs/decisions/`.
