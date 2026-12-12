# Implementation plan

Status: ☐ not started · ◐ partial · ☑ done and tested

| # | Milestone | Status | Notes |
|---|---|---|---|
| 0 | Research and architecture documents | ☑ | |
| 1 | Foundation: config, database, API, migrations, logging | ☑ |  |
| 2 | Memory foundation: collector, episodic and semantic memory | ☑ | Ingest is about 50 experiences/s; batch writes would speed it up |
| 3 | Retrieval: vector, BM25, graph, hybrid ranking | ◐ | Recall slows down with size: 475 ms median at 10,000 memories |
| 4 | Sleep runtime: scheduler, durable jobs, lifecycle | ☑ |  |
| 5 | Learning mechanisms | ◐ | LLM reflection benchmarked with one real model; real embeddings not tested |
| 6 | Governance | ☑ |  |
| 7 | REM Bench | ☑ | Held-out results in `docs/guides/rem-bench.md` |
| 8 | SDK and integrations | ☑ |  |
| 9 | Dashboard | ☑ |  |
| 10 | Production release | ◐ | Compose verified on one machine; CI written, not yet run; not deployed |

## Next

1. Repeat REM Bench with real embeddings, and with free text that the rules cannot read.
2. Profile recall and sleep at 10,000 memories and above. Batch the writes in `ExperienceCollector`.
3. Add an external benchmark, and scenarios hard enough to separate the ablations.
4. Find out why procedures do worse than raw memory when context is tight.
