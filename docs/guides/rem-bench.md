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
- **Seeds.** 0–9 are for development, and everything below uses seeds from 200. Earlier results used seeds 100–109.
  Runs with a language model on those seeds exposed defects in REM, so after the fixes all results were measured again
  on seeds that had not been used. See [what the first runs exposed](#what-the-first-runs-with-a-model-exposed).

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
| [Main](../../benchmarks/reports/main.md), 10 seeds | 0.757 | 0.800 | **0.847** | +0.090 [0.063, 0.115] | +0.047 [0.022, 0.073] |
| [Confident reader](../../benchmarks/reports/confident-reader.md), 10 seeds | 0.757 | 0.800 | **0.808** | +0.052 [0.020, 0.082] | +0.008 [−0.023, 0.040] |
| [Tight context](../../benchmarks/reports/tight-context.md), 10 seeds | 0.732 | 0.725 | **0.823** | +0.092 [0.067, 0.120] | +0.098 [0.072, 0.127] |
| [Long horizon](../../benchmarks/reports/long-horizon.md), 5 seeds | 0.802 | 0.831 | **0.939** | +0.137 [0.096, 0.180] | +0.108 [0.057, 0.170] |

Without memory, the agent scores 0.117 in the main run. The confident reader trusts the most confident memory
instead of the newest. Tight context allows 3 memories and 60 tokens. Long horizon has 30 sessions.

**Where REM is better**

- Facts that changed: 1.000 against 0.689 for `raw` in the main run. Without sleep, repeated old statements crowd the
  update out of the few memories that fit. Questions that need several facts improve for the same reason (1.000
  against 0.678).
- Repeated mistakes over 30 sessions: 0.031 against 0.170 (difference −0.139 [−0.209, −0.066]).
- Active memories: 95 against 140 after 12 sessions, and 131 against 315 after 30.

**Where REM is not better, or is worse**

- **Confident reader.** REM is not measurably better than `raw_hybrid`, which has the same retrieval and never sleeps.
  An agent that trusts confidence over recency loses most of the benefit of sleep.
- **Procedures** do not improve in 12 sessions: 0.708 against 0.713 in the main run, and 0.658 against 0.688 with
  tight context. They do over 30 sessions: 0.867 against 0.790.
- **Conflicting reports** do not improve: 0.756 against 0.778 in the main run.
- **Context** is larger: 80 tokens per question against 66 in the main run. Procedures are longer than episodes.
- **Precision** is lower: 0.344 against 0.703. Much of this comes from merging duplicates. `raw` fills its five places
  with copies of the same relevant statement, and each copy counts as relevant.

## With a language model

The same scenarios, with `gpt-6-luna` writing the lessons during sleep. The agent is still a fixed policy, and
embeddings are still the offline hashing embedder.

| Run | `raw` | `raw_hybrid` | `rem`, rules | `rem`, model | model − `raw` | model − rules |
|---|---|---|---|---|---|---|
| [12 sessions](../../benchmarks/reports/model-main.md), 10 seeds | 0.757 | 0.800 | 0.847 | **0.848** | +0.092 [0.065, 0.117] | +0.002 [0.000, 0.005] |
| [30 sessions](../../benchmarks/reports/model-long-horizon.md), 5 seeds | 0.802 | 0.831 | 0.939 | **0.944** | +0.142 [0.101, 0.183] | +0.005 [0.000, 0.014] |

**The model does as well as the rules here, and not measurably better.** The generated sentences are ones the rules
already understand, and scores leave little room above them. A model should matter on free text that the rules cannot
read, but this benchmark does not test that.

A sleep cycle took about 8 seconds and cost about $0.0009, at $0.10 per million input tokens and $0.50 per million
output tokens. These are single runs of a model whose answers vary. They were made
just before a later change to how conflicts close, which left the rule-based `rem` scores unchanged.

### What the first runs with a model exposed

On seeds 100–109, with the code of that time, REM with the model scored 0.818 over 12 sessions (rules: 0.828). Over
30 sessions it scored 0.804, below `raw_hybrid` (0.817) and far below the rules (0.929). Four defects were found and fixed:

- The model repeated recorded outcomes as extra memories, which crowded out others.
- It combined several facts into one memory, and recall then hid the separate facts.
- The tokenizer damaged quoted words that start with "s".
- If the model read one experience as two values of the same thing, the sleep cycle failed on every retry. This
  stopped the first run on the new seeds. The fix left the rule-based `rem` scores unchanged, checked for 12 and 30 sessions.

## What the ablations show

| Configuration | Task success | Active memories |
|---|---|---|
| `rem` | 0.847 | 95 |
| `rem_dense` (the retrieval of `raw`) | 0.847 | 95 |
| `rem_no_reconsolidation` | 0.850 | 109 |
| `rem_no_maturation` | 0.847 | 95 |
| `rem_no_forgetting` | 0.845 | 156 |
| `rem_no_association` | 0.847 | 95 |

**No ablated mechanism changes task success in a meaningful way.** The benefit seems to come from what they all
share: consolidation itself. Forgetting keeps storage smaller. This benchmark gives no evidence that reconsolidation,
maturation or association improve task success. That may be because the scenarios are too easy to need them, or
because they do not help. It cannot tell which.

**Learning gain is about zero** in the main run: 0.001 [−0.001, 0.002]. It compares the same questions just before and
just after each sleep. New episodes can be recalled before sleep, so a single cycle changes few answers. The advantage
over `raw` builds up across cycles instead. With the confident reader, the gain is 0.023.

## Limits

- **Bias.** The authors of REM wrote the scenarios, the agent and the rule-based reflector. The reflector understands
  the kinds of sentence that the generator writes. Expect smaller gains on real text.
- **Models.** One language model was tested, for reflection only. No run used a model as the agent or real embeddings.
- **Synthetic and small.** Ten facts and four tasks per scenario. An external benchmark is still needed.
- **Not a reproduction** of Microsoft's paper, which used other data and models.

## Run it

```bash
export REM_DATABASE_URL=postgresql+asyncpg://...   # with migrations applied
rem-bench run --seeds 5 --output benchmarks/reports/local/mine
scripts/reproduce-benchmarks.sh                    # the rule-based results; about an hour on 4 cores
REM_BENCH_MODEL=1 scripts/reproduce-benchmarks.sh  # also the model results; needs a configured LLM and costs money
```

The runner uses a temporary tenant and deletes it afterwards. Without a model, metrics repeat
exactly except sleep latency, and context tokens in the rare case of a tie between memories. Each report has a
`.json` file with every seed and a `.csv` file. You can also start runs on the dashboard's evaluation page.

To measure an LLM or real embeddings, configure them and add `--use-configured-models`. This costs money, and its
results will vary between runs.

## Speed

Measured with [`benchmarks/latency.py`](../../benchmarks/latency.py), over HTTP, on a 4-core laptop running the Compose
stack in Docker Desktop:

| | 1,000 memories | 10,000 memories |
|---|---|---|
| Recall, median / 95th percentile | 63 / 103 ms | 89 / 178 ms |
| Sleep cycle of 200 experiences, without a model | 2.2 s | 5.0 s |
| Ingest, batches of 500 from one client | 305 per second | 235 per second |

One run each, so treat these as rough: an earlier run gave 82 ms and 3.6 s at 10,000 memories. A model adds its own
response time to sleep. Sizes above 10,000 memories have not been measured.

Before [decision 0010](../decisions/README.md), recall took 475 / 808 ms and sleep 102 s at 10,000 memories. Agents
with more than about 2,000 memories may now use an approximate index. On 10,000 synthetic memories, it found the best
match for all 500 test questions, and 99.6 % or more of the matches that an exact search returns.
