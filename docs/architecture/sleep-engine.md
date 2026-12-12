# Sleep engine

## Execution model

A request, trigger or schedule inserts a `sleep_cycles` row and a `consolidation_jobs` row in one transaction.
Workers claim jobs with `FOR UPDATE SKIP LOCKED` and hold a lease that a heartbeat renews.

```
PENDING ──claim──▶ RUNNING ──commit──▶ COMPLETED
   │                 │ ├─ error, attempts left ─▶ PENDING (exponential backoff)
   │                 │ ├─ error, none left ─────▶ FAILED
   └── cancel ───────┴─┴─ cancel ───────────────▶ CANCELLED
```

**The plan/commit rule.** Stages read the database and add operations to an in-memory `SleepPlan`. Nothing in
memory tables changes until validation passes and one transaction applies the plan, marks the experiences
consolidated and completes the cycle.

| Failure | Result |
|---|---|
| Worker dies mid-cycle | Lease expires, another worker retries; no partial writes exist |
| Worker stalls, lease is taken over | Its commit checks the lease token (fencing) and aborts |
| Duplicate or concurrent request | The active cycle is returned |
| User edits a memory during sleep | Version mismatch at commit; that operation is skipped and reported |
| Invalid model output | One repair attempt, then the batch falls back to the rule-based reflector and the report says so |
| Retry after paid reflection | Reflection is checkpointed in `sleep_stage_runs` and reused for the same input |

## Stages

| # | Stage | What it does |
|---|---|---|
| 1 | `select` | Scores unconsolidated experiences by importance, recency, outcome, repetition and novelty; keeps the top N |
| 2 | `replay` | Groups by task and approach; counts successes and failures across sessions; loads related memories |
| 3 | `reflect` | Produces structured reflections: lessons, claims, hypotheses, uncertainties |
| 4 | `consolidate` | Turns grounded lessons into new memories or added evidence |
| 5 | `reconsolidate` | Resolves claims that disagree with existing memories |
| 6 | `mature` | Recomputes confidence and state from evidence |
| 7 | `forget` | Archives duplicates, expired, superseded and low-value memories |
| 8 | `associate` | Adds similarity, entity, temporal and provenance links |
| 9 | `validate` | Drops or blocks unsafe operations |
| – | `commit` | Applies the plan in one transaction |

Reconsolidation runs before maturation and forgetting, unlike the order in the original brief: a memory
contradicted in this cycle must not be promoted in it, and forgetting must know what was superseded.

## Conflict policy

Let the existing claim be *E* and a new claim with another value be *N*.

| Situation | Action |
|---|---|
| *E* is protected | A change proposal is opened for a human; *E* is untouched |
| *N* is an explicit update ("now", "changed to", "no longer") and is newer | *E* is revised to a new version; the old version stays in history |
| *N* is newer and seen in ≥ `supersede_sessions` independent sessions | *E* is revised |
| Otherwise | *E* loses confidence and is marked conflicted; *N* is stored as provisional; a `contradicts` link is added |

A conflict closes in favour of *E* when an explicit update, or `supersede_sessions` independent sessions, confirm *E*
after *N* was last seen.

A model can read one experience as stating two values. Neither is older then, so the explicit update wins, or both
are kept and marked conflicted. An experience that supports *E* keeps supporting it when *N* cites it too.

## Procedures

Outcomes of the same task are grouped by approach. Newer sessions count more: each older session weighs 0.6 times
the next one, so an approach that stopped working is dropped after a few failures instead of being outvoted by
its history.

A model may also write such a summary as a lesson of its own. The prompt asks it not to, and consolidation drops any
lesson that cites only recorded outcomes and uses no word beyond their tasks, approaches and ordinary reporting words.
A lesson with any other word, such as a condition or a reason, is kept. The stage reports the number dropped.

## Forgetting policy

Retention is `importance · confidence · e^(−λ·h)`, with *h* the hours since last use and λ = 0.001. Only episodes
already consolidated are eligible. Never eligible: protected memories, conflicted memories (they need review) and
memories inside the grace period. Low-value archival is capped at `max_archive_fraction` of active memories per
cycle; the rest waits and the report says so. Merged duplicates and expired memories do not count towards the cap,
because their content survives elsewhere or was given an end date.

When a claim is revised, or a rival claim loses a conflict, an episode that says nothing except the discarded value
is archived as superseded. Its
experience stays in the log and stays attached to the claim as `historical` evidence.

## Validation

Rejects operations that cite unknown experiences, target another agent or a protected memory, create a duplicate,
or fall below the confidence floor. It also checks that archiving does not orphan knowledge. A **retrieval
canary** queries with existing stable memories and reports if one would no longer be reachable.
