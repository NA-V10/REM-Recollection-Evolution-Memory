# Architecture decisions

### 0001: PostgreSQL as the job queue instead of Celery
**Decision.** Jobs live in `consolidation_jobs`, claimed with `SKIP LOCKED` and leases.
**Why.** The cycle and its job are created in one transaction, so neither can exist alone. A commit can be fenced
by the lease in the same database. Celery on Redis offers neither and adds a service.
**Cost.** Throughput is limited to hundreds of jobs per second, far above what sleep cycles need.

### 0002: pgvector instead of Qdrant
**Decision.** Vectors sit beside the memories they describe.
**Why.** Memory, version, evidence and vector change in one transaction; agent isolation uses one mechanism.
**Cost.** Above roughly ten million vectors a dedicated store may be needed.

### 0003: BM25 in SQL
**Decision.** Compute Okapi BM25 from `tsvector` positions. `ts_rank` is not BM25 (it has no IDF), and
extensions such as `pg_search` are absent from most managed PostgreSQL services.
**Cost.** Statistics are computed per query; cost grows with matching rows per agent.

### 0004: Consolidation is additive
**Decision.** Derived knowledge never replaces episodes. The Microsoft paper measured 48.4 % against 78.4 % when
clusters were merged into summaries.
**Cost.** More storage, partly recovered by archiving duplicates.

### 0005: Maturation by independent evidence, not by elapsed time
**Decision.** Distinct sessions drive confidence and state. An optional minimum age guards stability.

### 0006: Four distributions rather than eight
**Decision.** `rem_engine` contains core, memory, sleep, retrieval, governance and evaluation as subpackages.
They share one schema and are always released together. The SDK and integrations ship separately because agents
install them without the engine.

### 0007: A rule-based reflector ships as the default
**Decision.** REM runs offline and deterministically without API keys. It understands structured outcomes
(`task`, `approach`, `outcome`) and simple statements of fact.
**Cost.** It is far less capable than an LLM. Production use should configure one.

### 0008: Redis is optional
**Decision.** Redis only shares rate-limit counters between API replicas. Without it, limits are per process.

### 0009: The dashboard holds the API key on its server
**Decision.** The browser calls a same-origin proxy that adds the key. The proxy accepts only configured host names
and same-site requests.
**Cost.** The dashboard has no user accounts: whoever can open it acts with its key. It is published on localhost
only, and needs an authenticating proxy in front of it anywhere else.
