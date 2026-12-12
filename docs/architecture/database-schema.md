# Database schema

PostgreSQL 17 with pgvector ≥ 0.8. Source of truth: `rem_engine/core/models.py` and `migrations/`.

```mermaid
erDiagram
  tenants ||--o{ api_keys : issues
  tenants ||--o{ agents : owns
  agents ||--|| agent_configurations : has
  agents ||--o{ sessions : runs
  sessions ||--o{ experiences : contains
  agents ||--o{ memories : owns
  memories ||--o{ memory_versions : history
  memories ||--o{ memory_evidence : "supported by"
  experiences ||--o{ memory_evidence : "evidence for"
  memories ||--o{ memory_relationships : links
  memories ||--o{ memory_entities : mentions
  entities ||--o{ memory_entities : "mentioned in"
  agents ||--o{ sleep_cycles : sleeps
  sleep_cycles ||--o{ sleep_stage_runs : stages
  sleep_cycles ||--o{ sleep_cycle_experiences : processes
  sleep_cycles ||--o{ memory_versions : produces
  sleep_cycles ||--o| consolidation_jobs : "executed by"
  agents ||--o{ change_proposals : "awaiting review"
  evaluations ||--o{ evaluation_results : contains
  tenants ||--o{ audit_logs : records
```

## Notes

- **Tables beyond the original list:** `tenants`, `api_keys` (isolation and authentication), `entities`,
  `memory_entities` (graph), `sleep_cycle_experiences` (cycle inputs), `change_proposals` (human approval).
- **Same-agent guarantee.** `memories` and `experiences` have `UNIQUE (id, agent_id)`; evidence and
  relationship rows reference that pair, so a cross-agent link cannot be stored.
- **One active cycle per agent.** A partial unique index on `sleep_cycles(agent_id)` where status is
  `pending` or `running`. Concurrent requests resolve to the same cycle.
- **Optimistic concurrency.** `memories.version` is checked on every update; `(memory_id, version)` is unique in
  `memory_versions`, which stores a full snapshot, the reason and the actor.
- **Claims.** `claim_key` and `claim_value` hold the normalised form of a fact such as
  `staging.region = eu-west-1`. Two active memories with the same key and different values are a conflict.
- **Vectors** are `vector(768)` with an HNSW cosine index, used for large agents (decision 0010). `embedding_model`
  is stored per row, and only vectors from the current model are compared. Changing the dimension needs a migration
  and re-embedding.
- **Deletion.** Deleting an agent cascades to all its data. Nothing else deletes memory.
