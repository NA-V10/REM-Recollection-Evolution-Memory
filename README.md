# REM

**Memory infrastructure for AI agents.** Agents record what happens to them. While they are idle, REM *sleeps*: it
replays those experiences and turns them into facts and procedures with evidence. Next time, the agent recalls
them.

```
Monday: solved after 3 attempt(s)
Sleep …: completed in 1.5s. 5 experiences, 3 memories created, 0 updated, 0 archived, 9 links.
Tuesday: solved after 1 attempt(s)
Sleep …: completed in 0.9s. 2 experiences, 0 memories created, 2 updated, 2 archived, 4 links.
Staging: The region of staging is now eu-west-1.
  v1 created: The region of staging is us-east-1.
  v2 reconsolidated: The region of staging is now eu-west-1.
```

That is the output of [`examples/quickstart.py`](examples/quickstart.py).

## Quickstart

You need Docker and Python 3.12 or newer.

```bash
cp .env.example .env        # then set REM_API_KEY and POSTGRES_PASSWORD, e.g. from: openssl rand -hex 24
docker compose up -d --build --wait

pip install ./packages/sdk
REM_API_KEY=<your key> python examples/quickstart.py
```

In PowerShell, set the key with `$env:REM_API_KEY = "<your key>"` first.

- Dashboard: <http://localhost:3000>
- API reference: <http://localhost:8000/docs>

If a port is taken, change it in `.env`.

## Use it

```python
from rem import REM

async with REM("http://localhost:8000", agent_id="coding-agent", api_key=key) as memory:
    async with memory.session("session-001"):
        await memory.record(
            "task_outcome",
            "Approach 'expand and contract' succeeded for task 'schema migration'.",
            task="schema migration",
            approach="expand and contract",
            outcome="success",
        )

    report = await memory.sleep()

    found = await memory.recall("How do I migrate a schema?", limit=5)
    prompt = found.as_context()  # fenced as untrusted data, ready for a prompt
```

`SyncREM` has the same methods without `await`. There are adapters for LangGraph, the OpenAI Agents SDK and plain
Python: see the [SDK and integrations guide](docs/guides/sdk.md).

## What sleep does

![A sleep cycle in the dashboard](docs/images/sleep.png)

| Stage | Result |
|---|---|
| Select, replay, reflect | Picks experiences worth learning from and drafts lessons from them |
| Consolidate | Stores lessons as facts and procedures, each linked to its evidence |
| Reconsolidate | Revises a fact when newer evidence contradicts it, and keeps the old version |
| Mature | Raises or lowers confidence by the number of *independent sessions* that agree |
| Forget | Archives duplicates and stale episodes. Nothing is deleted |
| Associate | Links related memories |
| Validate, commit | Checks the whole plan, then applies it in one transaction |

A crash or a cancelled cycle leaves memory unchanged, and invalid model output never reaches it. Sleep never changes a
protected memory without your approval. See the [sleep engine design](docs/architecture/sleep-engine.md).

## Does it help?

REM Bench compares agents on the same synthetic scenarios. These are 10 held-out seeds (5 for 30 sessions):

| Task success | Raw memory | Raw memory, REM's retrieval | REM | REM − raw memory |
|---|---|---|---|---|
| 12 sessions | 75.7 % | 80.0 % | **84.7 %** | +9.0 points [6.3, 11.5] |
| 30 sessions | 80.2 % | 83.1 % | **93.9 %** | +13.7 points [9.6, 18.0] |

Brackets are 95 % intervals. Most of the gain is on facts that changed and questions that need several facts.
Procedures improve only over 30 sessions, and REM uses about 25 % more context per question.

These results use REM's built-in rules, without an LLM. With `gpt-6-luna` writing the lessons, REM scored 84.8 % and
94.4 %: as good as the rules, but not measurably better on these simple sentences.

Read these with care. The benchmark is synthetic and written by the same people as REM. In it, **turning off any
single mechanism** (reconsolidation, maturation, forgetting or association) **hardly changes task success**, so it
does not show that each of them earns its place. Measured learning gain per sleep is about zero. The
[benchmark guide](docs/guides/rem-bench.md) has every number, including where REM is worse.

## Models

REM works without any model or key. It then uses a rule-based reflector, which understands structured outcomes and
simple statements of fact, and a hashing embedder, which matches words and not meaning. That is enough to try REM
and to run the tests. For real use, set an OpenAI-compatible LLM and 768-dimension embeddings in `.env`. Choose the
embeddings before you store data: vectors from different models cannot be compared.

## Status

Version 0.1, not yet used in production. One real LLM has been tested, for reflection (`gpt-6-luna`). Not tested so
far: a real embedding provider, more than one machine, and trace export.

On a laptop, median recall took 63 ms with 1,000 memories and 89 ms with 10,000. A sleep cycle of 200 experiences took
2 and 5 seconds, plus the response time of the LLM if you use one. Larger memories have not been measured.

## Documentation

| | |
|---|---|
| [SDK and integrations](docs/guides/sdk.md) | Python client, LangGraph, OpenAI Agents SDK |
| [REST API](docs/api/README.md) | Authentication, endpoints, errors, paging |
| [Deployment and security](docs/guides/deployment.md) | What to change before exposing REM |
| [REM Bench](docs/guides/rem-bench.md) | Method, results, limits |
| [System design](docs/architecture/system-design.md) | Components, lifecycle, retrieval, threats |
| [Research notes](docs/research/microsoft-memory-architecture.md) | What REM takes from Microsoft's paper, and what it does not claim |
| [Decisions](docs/decisions/README.md) | Why it is built this way |

## Development

```bash
pip install -e packages/engine -e packages/sdk -e packages/integrations -e apps/api -r requirements-dev.txt
docker run -d --name rem-test-pg -e POSTGRES_USER=rem -e POSTGRES_PASSWORD=rem -p 127.0.0.1:55433:5432 pgvector/pgvector:pg17
export REM_TEST_DATABASE_URL=postgresql+asyncpg://rem:rem@127.0.0.1:55433/rem_test   # dropped on every run
pytest
ruff check . && ruff format --check . && mypy
cd apps/dashboard && npm ci && npm run lint && npm run typecheck && npm run build
```

[CLAUDE.md](CLAUDE.md) lists the rules that changes must not break.

## License

[Apache-2.0](LICENSE)
