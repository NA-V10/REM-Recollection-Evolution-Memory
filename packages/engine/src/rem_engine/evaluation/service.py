"""Runs a benchmark, stores its results and exports them."""

import csv
import io
import platform
import statistics
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from rem_engine.core.clock import Clock
from rem_engine.core.config import Settings
from rem_engine.core.db import SessionFactory
from rem_engine.core.enums import CycleStatus, JobType
from rem_engine.core.models import ConsolidationJob, Evaluation, EvaluationResult, Tenant
from rem_engine.evaluation.agent import Reader
from rem_engine.evaluation.configurations import CONFIGURATIONS, MAIN
from rem_engine.evaluation.runner import ScenarioRun
from rem_engine.evaluation.scenario import DATASET, generate
from rem_engine.evaluation.stats import Estimate, estimate, paired_difference
from rem_engine.memory.providers import HashingEmbedder, build_embedder
from rem_engine.sleep import jobs
from rem_engine.sleep.reflection import RuleReflector

Results = dict[str, dict[int, dict[str, Any]]]  # configuration → seed → metrics
OnResult = Callable[[str, int, dict[str, Any]], Awaitable[None]]


class EvaluationConfig(BaseModel):
    name: str = Field("REM Bench", min_length=1, max_length=200)
    seeds: list[int] = Field(default=[0, 1, 2, 3, 4], min_length=1, max_length=100)
    configurations: list[str] = Field(default=MAIN, min_length=1)
    sessions: int = Field(12, ge=8, le=40)
    top_k: int = Field(5, ge=1, le=50)
    token_budget: int = Field(150, ge=20, le=100_000)
    reader: Reader = "latest"
    use_configured_models: bool = Field(
        False, description="Use the configured LLM and embeddings instead of the deterministic ones"
    )

    @field_validator("configurations")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        if unknown := set(value) - set(CONFIGURATIONS):
            raise ValueError(f"unknown configurations: {', '.join(sorted(unknown))}")
        return list(dict.fromkeys(value))

    @field_validator("seeds")
    @classmethod
    def _unique(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))


async def run_benchmark(
    sessions: SessionFactory, settings: Settings, config: EvaluationConfig, on_result: OnResult | None = None
) -> Results:
    """Run every configuration on every seed inside a temporary tenant."""
    async with sessions.begin() as db:
        tenant = Tenant(name=f"bench-{uuid.uuid4()}")
        db.add(tenant)
    embedder = build_embedder(settings) if config.use_configured_models else HashingEmbedder()
    reflector = None if config.use_configured_models else RuleReflector()
    results: Results = {name: {} for name in config.configurations}
    try:
        for seed in config.seeds:
            scenario = generate(seed, config.sessions)
            for name in config.configurations:
                run = ScenarioRun(
                    sessions,
                    settings,
                    tenant.id,
                    CONFIGURATIONS[name],
                    scenario,
                    embedder,
                    reflector,
                    top_k=config.top_k,
                    token_budget=config.token_budget,
                    reader=config.reader,
                )
                results[name][seed] = await run.run()
                if on_result:
                    await on_result(name, seed, results[name][seed])
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(Tenant).where(Tenant.id == tenant.id))
    return results


def summarize(config: EvaluationConfig, results: Results) -> dict[str, Any]:
    """Aggregate per configuration, plus paired differences against the raw baseline."""

    def column(name: str, metric: str) -> list[float]:
        values = [results[name][s].get(metric) for s in config.seeds]
        return [float(v) for v in values if isinstance(v, int | float)]

    summary: dict[str, Any] = {
        "dataset": DATASET,
        "environment": {"python": platform.python_version(), "platform": platform.system()},
        "configurations": {},
        "versus_raw": {},
    }
    for name, by_seed in results.items():
        metrics = next(iter(by_seed.values()))
        scalar = [m for m, v in metrics.items() if not isinstance(v, dict | list)]
        estimates: dict[str, Estimate] = {m: estimate(c) for m in scalar if (c := column(name, m))}
        categories = {
            c: round(statistics.fmean(r["success_by_category"][c] for r in by_seed.values()), 4)
            for c in metrics["success_by_category"]
        }
        curves = [r["storage_growth"] for r in by_seed.values() if r["storage_growth"]]
        summary["configurations"][name] = {
            "description": CONFIGURATIONS[name].description,
            "metrics": {m: e.model_dump() for m, e in estimates.items()},
            "success_by_category": categories,
            "storage_growth": [round(statistics.fmean(point), 2) for point in zip(*curves, strict=True)],
        }
    if "raw" in results:
        for name in results:
            if name == "raw":
                continue
            summary["versus_raw"][name] = {
                metric: paired_difference(a, b).model_dump()
                for metric in ("task_success", "context_tokens", "active_memories", "repeated_mistake_rate")
                if len(a := column(name, metric)) == len(b := column("raw", metric)) and a
            }
    return summary


def to_csv(results: Results) -> str:
    """One row per configuration and seed."""
    rows = []
    for name, by_seed in results.items():
        for seed, metrics in by_seed.items():
            row: dict[str, Any] = {"configuration": name, "seed": seed}
            for key, value in metrics.items():
                if isinstance(value, dict):
                    row |= {f"{key}.{k}": v for k, v in value.items()}
                elif not isinstance(value, list):
                    row[key] = value
            rows.append(row)
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


async def request_evaluation(
    db: AsyncSession, clock: Clock, tenant_id: uuid.UUID, config: EvaluationConfig
) -> Evaluation:
    evaluation = Evaluation(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=config.name,
        status=CycleStatus.PENDING,
        config=config.model_dump(mode="json"),
        created_at=clock.now(),
    )
    db.add(evaluation)
    await db.flush()
    db.add(
        ConsolidationJob(
            type=JobType.EVALUATION,
            evaluation_id=evaluation.id,
            status=CycleStatus.PENDING,
            max_attempts=2,
            available_at=func.now(),
            created_at=func.now(),
        )
    )
    return evaluation


async def load_results(db: AsyncSession, evaluation_id: uuid.UUID) -> Results:
    results: Results = {}
    rows = await db.scalars(
        select(EvaluationResult)
        .where(EvaluationResult.evaluation_id == evaluation_id)
        .order_by(EvaluationResult.seed)
    )
    for row in rows:
        results.setdefault(row.configuration, {})[row.seed] = row.metrics
    return results


async def run_evaluation_job(sessions: SessionFactory, settings: Settings, lease: jobs.Lease) -> None:
    async with sessions() as db:
        evaluation = await db.get_one(Evaluation, lease.target_id)
        config = EvaluationConfig.model_validate(evaluation.config)

    async def store(name: str, seed: int, metrics: dict[str, Any]) -> None:
        async with sessions.begin() as db:
            statement = insert(EvaluationResult).values(
                id=uuid.uuid4(),
                evaluation_id=lease.target_id,
                configuration=name,
                seed=seed,
                metrics=metrics,
            )
            await db.execute(
                statement.on_conflict_do_update(
                    index_elements=["evaluation_id", "configuration", "seed"], set_={"metrics": metrics}
                )
            )

    results = await run_benchmark(sessions, settings, config, store)
    async with sessions.begin() as db:
        await jobs.fence(db, lease)
        await db.execute(
            update(Evaluation)
            .where(Evaluation.id == lease.target_id)
            .values(summary=summarize(config, results))
        )
        await jobs.complete(db, lease)
