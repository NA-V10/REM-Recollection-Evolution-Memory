# REM Bench

REM Bench asks one question: does an agent do better because it slept? It runs agents with identical behaviour and
different memory through the same sessions, on the real engine and a real database.

## Method

- **Scenarios.** 12 sessions, one simulated day apart. Facts are stated, repeated, changed, or contradicted once by a
  wrong report. Four recurring tasks each have one approach that works; for one task, that approach changes halfway.
  Six irrelevant events per session add noise. The correct answer is known at every point.
- **Agent.** A fixed policy, not a model. It sees only the text, date and confidence of recalled memories. It never
  sees which configuration is running. Exploration uses the same random choices in every configuration.
- **Limits per question.** Five memories and 150 tokens, unless stated otherwise.
- **Statistics.** The seed is the unit of replication. Intervals are 95 % bootstrap intervals over seeds, and
  comparisons are paired by seed. They are not corrected for the number of comparisons.
- **Seeds.** 0–9 are for development, and everything below uses seeds from 100. Development runs exposed two defects,
  which were fixed before the held-out runs: knowledge ranked below its own episodes, and procedures adapted too slowly.

| Configuration | Memory |
|---|---|
| `no_memory` | None |
| `raw` | Every experience, dense retrieval, no sleep |
| `raw_hybrid` | Control: every experience, REM's retrieval, no sleep |
| `rem` | REM, sleeping after every session |

## Results

Task success, and how much REM differs from each baseline:

| Run | `raw` | `raw_hybrid` | `rem` | `rem` − `raw` | `rem` − `raw_hybrid` |
|---|---|---|---|---|---|
| [Main](../../benchmarks/reports/main.md), 10 seeds | 0.733 | 0.763 | **0.828** | +0.095 [0.055, 0.133] | +0.065 [0.035, 0.093] |
| [Confident reader](../../benchmarks/reports/confident-reader.md), 10 seeds | 0.733 | 0.763 | **0.797** | +0.063 [0.030, 0.095] | +0.033 [0.008, 0.058] |
| [Tight context](../../benchmarks/reports/tight-context.md), 10 seeds | 0.727 | 0.687 | **0.797** | +0.070 [0.022, 0.113] | +0.110 [0.053, 0.160] |
| [Long horizon](../../benchmarks/reports/long-horizon.md), 5 seeds | 0.793 | 0.817 | **0.929** | +0.136 [0.089, 0.166] | +0.112 [0.075, 0.146] |

Without memory, the agent scores 0.087 in the main run. The confident reader trusts the most confident memory
instead of the newest. Tight context allows 3 memories and 60 tokens. Long horizon has 30 sessions.

**Where REM is better**

- Facts that changed: 1.000 against 0.622 for `raw` in the main run. Without sleep, repeated old statements crowd the
  update out of the few memories that fit.
- Active memories: 94 against 140 after 12 sessions, and 131 against 316 after 30.

**Where REM is not better, or is worse**

- **Procedures** barely improve: 0.658 against 0.654 in the main run. With tight context REM is worse (0.596 against
  0.646) and repeats more mistakes (0.109 against 0.053; difference +0.056 [0.020, 0.094]).
- **Conflicting reports** do not improve: 0.767 against 0.778 in the main run.
- **Context** is larger: 82 tokens per question against 66 in the main run. Procedures are longer than episodes.
- **Precision** is lower: 0.349 against 0.704. Much of this comes from merging duplicates. `raw` fills its five places
  with copies of the same relevant statement, and each copy counts as relevant.

## What the ablations show

| Configuration | Task success | Active memories |
|---|---|---|
| `rem` | 0.828 | 94 |
| `rem_dense` (the retrieval of `raw`) | 0.828 | 94 |
| `rem_no_reconsolidation` | 0.830 | 109 |
| `rem_no_maturation` | 0.828 | 94 |
| `rem_no_forgetting` | 0.828 | 156 |
| `rem_no_association` | 0.828 | 94 |

**No ablated mechanism changes task success in a meaningful way.** The benefit seems to come from what they all
share: consolidation itself. Forgetting keeps storage smaller. This benchmark gives no evidence that reconsolidation,
maturation or association improve task success. That may be because the scenarios are too easy to need them, or
because they do not help. It cannot tell which.

**Learning gain is about zero** in the main run: 0.002 [−0.001, 0.004]. It compares the same questions just before and
just after each sleep. New episodes can be recalled before sleep, so a single cycle changes few answers. The advantage
over `raw` builds up across cycles instead. With the confident reader, the gain is 0.023.

## Limits

- **Bias.** The authors of REM wrote the scenarios, the agent and the rule-based reflector. The reflector understands
  the kinds of sentence that the generator writes. Expect smaller gains on real text.
- **No language model** was used, neither for the agent nor for reflection. Sleep cost is therefore zero here. These
  results do not say how REM performs with one.
- **Synthetic and small.** Ten facts and four tasks per scenario. An external benchmark is still needed.
- **Not a reproduction** of Microsoft's paper, which used other data and models.

## Run it

```bash
export REM_DATABASE_URL=postgresql+asyncpg://...   # with migrations applied
rem-bench run --seeds 5 --output benchmarks/reports/local/mine
scripts/reproduce-benchmarks.sh                    # everything above; about an hour on 4 cores
```

The runner uses a temporary tenant and deletes it afterwards. All metrics repeat exactly, except sleep latency. Each
report has a `.json` file with every seed and a `.csv` file. You can also start runs on the dashboard's evaluation page.

To measure an LLM or real embeddings, configure them and add `--use-configured-models`. This costs money, and its
results will vary between runs.

## Speed

Measured with [`benchmarks/latency.py`](../../benchmarks/latency.py), over HTTP, on a 4-core laptop running the Compose
stack in Docker Desktop:

| | 1,000 memories | 10,000 memories |
|---|---|---|
| Recall, median / 95th percentile | 61 / 137 ms | 475 / 808 ms |
| Sleep cycle of 200 experiences | 11 s | 102 s |

Ingest reached 50 experiences per second in batches of 500 from one client (1,000-memory run). One run each, so treat
these as rough. Recall and sleep slow down as an agent's memory grows. They need work before REM suits agents with
tens of thousands of memories.
