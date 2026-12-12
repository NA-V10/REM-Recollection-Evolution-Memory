"""``rem-bench``: generate datasets and run benchmarks from the command line."""

import argparse
import asyncio
import json
import logging
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from rem_engine.core.config import Settings
from rem_engine.core.db import create_engine, create_session_factory
from rem_engine.evaluation.configurations import CONFIGURATIONS, MAIN
from rem_engine.evaluation.scenario import generate
from rem_engine.evaluation.service import EvaluationConfig, Results, run_benchmark, summarize, to_csv

_TABLE = [
    ("task_success", "Task success"),
    ("retrieval_precision", "Precision"),
    ("retrieval_recall", "Recall"),
    ("repeated_mistake_rate", "Repeated mistakes"),
    ("contradiction_rate", "Contradictions"),
    ("context_tokens", "Context tokens"),
    ("active_memories", "Active memories"),
    ("learning_gain", "Learning gain"),
]


def main() -> None:
    parser = argparse.ArgumentParser(prog="rem-bench", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    make = commands.add_parser("generate", help="write scenario files")
    make.add_argument("directory", type=Path)
    make.add_argument("--seeds", type=int, default=5)

    run = commands.add_parser("run", help="run a benchmark against REM_DATABASE_URL")
    run.add_argument("--seeds", type=int, default=5, help="number of seeds, starting at --first-seed")
    run.add_argument("--first-seed", type=int, default=0)
    run.add_argument("--configurations", nargs="+", default=MAIN, choices=list(CONFIGURATIONS))
    run.add_argument("--ablations", action="store_true", help="run every configuration")
    run.add_argument("--top-k", type=int, default=5)
    run.add_argument("--token-budget", type=int, default=150)
    run.add_argument("--sessions", type=int, default=12)
    run.add_argument("--reader", choices=["latest", "confident"], default="latest")
    run.add_argument("--use-configured-models", action="store_true")
    run.add_argument("--jobs", type=int, default=1, help="seeds to run in parallel processes")
    run.add_argument("--output", type=Path, help="write <output>.json, <output>.csv and <output>.md")

    args = parser.parse_args()
    if args.command == "generate":
        args.directory.mkdir(parents=True, exist_ok=True)
        for seed in range(args.seeds):
            text = generate(seed).model_dump_json(indent=1)
            (args.directory / f"seed-{seed:02d}.json").write_text(text + "\n", encoding="utf-8", newline="\n")
        return
    asyncio.run(_run(args))


async def _run(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.WARNING)
    config = EvaluationConfig(
        seeds=list(range(args.first_seed, args.first_seed + args.seeds)),
        configurations=list(CONFIGURATIONS) if args.ablations else args.configurations,
        sessions=args.sessions,
        top_k=args.top_k,
        token_budget=args.token_budget,
        reader=args.reader,
        use_configured_models=args.use_configured_models,
    )
    parts = [config.model_copy(update={"seeds": [seed]}) for seed in config.seeds]
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        finished = await asyncio.gather(*(loop.run_in_executor(pool, _run_part, p) for p in parts))
    results: Results = {name: {} for name in config.configurations}
    for part in finished:
        for name, by_seed in part.items():
            results[name] |= by_seed
    summary = summarize(config, results)
    report = to_markdown(config, summary)
    print("\n" + report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        document = {"config": config.model_dump(mode="json"), "summary": summary, "results": results}
        for suffix, text in (
            (".json", json.dumps(document, indent=1) + "\n"),
            (".csv", to_csv(results)),
            (".md", report),
        ):
            args.output.with_suffix(suffix).write_text(text, encoding="utf-8", newline="\n")


def _run_part(config: EvaluationConfig) -> Results:
    """Run some seeds in a process of their own. Seeds are independent, so this changes only timings."""

    async def run() -> Results:
        settings = Settings()
        engine = create_engine(settings.database_url)

        async def progress(name: str, seed: int, metrics: dict[str, Any]) -> None:
            print(f"seed {seed:>3}  {name:<24} success {metrics['task_success']:.3f}", flush=True)

        try:
            return await run_benchmark(create_session_factory(engine), settings, config, progress)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def to_markdown(config: EvaluationConfig, summary: dict[str, Any]) -> str:
    def cell(value: dict[str, float] | None) -> str:
        return f"{value['mean']:.3f} [{value['ci_low']:.3f}, {value['ci_high']:.3f}]" if value else "n/a"

    lines = [
        f"Dataset `{summary['dataset']}`, {len(config.seeds)} seeds, {config.sessions} sessions, "
        f"top-k {config.top_k}, {config.token_budget}-token budget, `{config.reader}` reader. "
        "Mean [95 % bootstrap interval over seeds].",
        "",
        "| Configuration | " + " | ".join(label for _, label in _TABLE) + " |",
        "|---|" + "---|" * len(_TABLE),
    ]
    for name, entry in summary["configurations"].items():
        lines.append(f"| `{name}` | " + " | ".join(cell(entry["metrics"].get(m)) for m, _ in _TABLE) + " |")
    categories = sorted({c for e in summary["configurations"].values() for c in e["success_by_category"]})
    lines += ["", "Task success by category:", "", "| Configuration | " + " | ".join(categories) + " |"]
    lines.append("|---|" + "---|" * len(categories))
    for name, entry in summary["configurations"].items():
        values = " | ".join(f"{entry['success_by_category'][c]:.3f}" for c in categories)
        lines.append(f"| `{name}` | {values} |")
    if summary["versus_raw"]:
        lines += ["", "Paired difference in task success against `raw`:", ""]
        for name, metrics in summary["versus_raw"].items():
            lines.append(f"- `{name}`: {cell(metrics['task_success'])}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
