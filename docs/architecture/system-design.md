# System design

```mermaid
flowchart LR
  A[Agent + SDK] -->|REST| API[rem-api]
  D[Dashboard] -->|server-side proxy| API
  API -->|experiences, recall| PG[(PostgreSQL + pgvector)]
  API -->|enqueue in same txn| PG
  W[rem-worker<br/>scheduler + sleep engine] -->|claim job, commit plan| PG
  W --> L[LLM / embeddings<br/>OpenAI-compatible or local]
  API --> L
  API -.->|shared rate limits| R[(Redis, optional)]
```

Two processes share one database. The API never consolidates; the worker never serves requests, so sleep
cannot slow an agent down.

## Data path

1. **Ingest.** Input is validated, secrets are redacted, injection patterns flagged, and duplicates dropped by
   `(agent, dedup_key)`. The experience is stored unchanged afterwards: it is the evidence of record.
2. **Encode.** Memorable event types also create an *episodic memory* in the same transaction, linked to the
   experience. An agent can recall it immediately, before any sleep (the paper's dual-trace principle). If the
   embedding provider is down the row is stored without a vector and the next sleep cycle fills it in.
3. **Sleep.** See [sleep-engine.md](sleep-engine.md).
4. **Recall.** Hybrid retrieval over active memories of one agent.

## Memory lifecycle

```mermaid
stateDiagram-v2
  [*] --> provisional
  provisional --> developing: 2 independent sessions
  developing --> stable: 3 sessions, confidence ≥ 0.8, no open conflict, minimum age
  stable --> developing: contradicted
  developing --> provisional: contradicted
  provisional --> archived
  developing --> archived
  stable --> archived: superseded
  archived --> provisional: restore (returns to its previous state)
```

Confidence is `(s + 1) / (s + c + 2)`, where *s* and *c* are the numbers of distinct **sessions** that support
and contradict the memory. One session gives 0.67, three give 0.80. Hypotheses are capped at 0.6.

## Retrieval

Candidates come from three sources: pgvector cosine search, BM25 computed in SQL over `tsvector`, and graph
expansion from the best seeds. The relevance score is

`r = w_d·dense + w_b·bm25/max(bm25) + w_g·graph`

and the final score multiplies it by bounded priors:

`score = r · (1 − α_rec + α_rec·recency) · (1 − α_imp + α_imp·importance) · (1 − α_conf + α_conf·confidence)`

Multiplying keeps a recent but irrelevant memory from outranking a relevant one. Then:

1. *Lifting* ranks derived knowledge at least as high as the episodes behind it. A summary is longer than each
   episode, so length normalisation would otherwise bury it. Conflicted memories and hypotheses are not lifted.
2. *Evidence collapsing* drops an episode when a fact or procedure derived from all of its evidence already ranks
   above it. Free-text knowledge never hides its evidence, because it may summarise several things.
3. MMR reranking removes near-repeats.

Memories flagged as possible prompt injection are left out unless the request sets `include_suspicious`. Every weight is per-agent configuration, and any request can override the strategy.

## Security model

| Threat | Control |
|---|---|
| Cross-tenant or cross-agent read | Agent resolved inside the key's tenant; every query filters on `agent_id`; foreign IDs return 404 |
| Cross-agent links | Composite foreign keys `(memory_id, agent_id)` |
| Over-broad credentials | Keys may be bound to one agent; roles `admin`, `agent`, `viewer` |
| Prompt injection through memory | Flagged at ingest and kept out of derived knowledge; recall is returned as data and the SDK fences it as untrusted |
| Model writes arbitrary data | Schema, grounding and plan validation; no SQL access |
| Secrets in memory | Redacted before storage; API keys are stored as SHA-256 of 256-bit random values and never logged |

Pattern-based injection detection is a filter, **not** a guarantee. Fencing recalled text is the main defence.

## Main risks

| Risk | Mitigation | Residual |
|---|---|---|
| Consolidation destroys detail | Additive design; archival is reversible | Storage grows with evidence |
| False generalisation | Evidence required; session-independent confidence; hypothesis cap | A biased agent can still mislead itself |
| Wrong contradiction resolved | Only explicit updates revise at once; others are flagged; protected memories need approval | Heuristic reflector understands few phrasings |
| Vector recall under agent filter | pgvector iterative scan | Very small agents in a very large table |
| Benchmark bias | Published dataset generator, ablations, raw+hybrid control | Synthetic data; external benchmark still needed |
