"""REM Bench must be deterministic, honest about its ground truth, and repeatable."""

import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rem_engine.core.config import Settings
from rem_engine.core.db import create_engine, create_session_factory
from rem_engine.evaluation.agent import ContextItem, answer_fact, choose_approach
from rem_engine.evaluation.scenario import Question, Scenario, Task, generate
from rem_engine.evaluation.service import EvaluationConfig, run_benchmark, summarize, to_csv
from rem_engine.evaluation.stats import estimate, paired_difference

DATASET = Path(__file__).parents[2] / "benchmarks" / "datasets" / "multi-session-v1"
DAY = datetime(2026, 1, 1, tzinfo=UTC)


def item(text: str, day: int = 0, confidence: float = 0.5) -> ContextItem:
    return ContextItem(text, DAY + timedelta(days=day), confidence)


@pytest.mark.parametrize("path", sorted(DATASET.glob("*.json")), ids=lambda p: p.stem)
def test_committed_dataset_matches_the_generator(path):
    committed = Scenario.model_validate_json(path.read_text(encoding="utf-8"))
    assert committed == generate(committed.seed)


@pytest.mark.parametrize("seed", range(20))
def test_scenarios_are_answerable(seed):
    scenario = generate(seed)
    said: dict[str, list[str]] = {}
    for session in scenario.sessions:
        for event in session.events:
            if event.key:
                said.setdefault(event.key, []).append(event.content.lower())
        for question in (q for t in session.tasks for q in t.questions):
            truth = session.facts[question.key]
            assert any(truth in text for text in said[question.key]), (session.id, question.key)
        assert set(session.procedures) == set(scenario.approaches)
    assert scenario.sessions[0].procedures != scenario.sessions[-1].procedures  # one approach drifts


def test_agent_reads_facts():
    q = Question(key="k", attribute="port", service="billing", candidates=["5432", "6543"])
    old, new = item("The port of billing is 5432.", 0, 0.9), item("The port of billing is now 6543.", 1, 0.5)
    assert answer_fact(q, [new, old], "latest") == "6543"
    assert answer_fact(q, [new, old], "confident") == "5432"
    ambiguous = item("The port of billing was 5432 and is now 6543.", 2)
    assert answer_fact(q, [ambiguous, item("The port of search is 5432.")], "latest") is None


def test_agent_chooses_procedures():
    task = Task(id="t", kind="procedure", category="procedure", procedure="slow query", approaches=["a", "b"])
    rng = random.Random(0)
    failed = item("Approach 'a' failed because it timed out, for task 'slow query'.")
    assert choose_approach(task, [failed], rng) == "b"
    assert choose_approach(task, [item("For task 'slow query': use 'a'; avoid 'b'.")], rng) == "a"
    assert (
        choose_approach(task, [failed, item("Approach 'a' succeeded for task 'slow query'.", 1)], rng) == "a"
    )
    other = item("Approach 'a' succeeded for task 'memory leak'.")
    assert {choose_approach(task, [other], rng) for _ in range(50)} == {"a", "b"}


def test_statistics():
    e = estimate([0.2, 0.4, 0.6])
    assert (e.mean, e.n) == (0.4, 3) and e.ci_low <= e.mean <= e.ci_high and e == estimate([0.2, 0.4, 0.6])
    assert estimate([0.5]).ci_low == 0.5
    constant = paired_difference([0.5, 0.9], [0.4, 0.8])
    assert constant.mean == constant.ci_low == constant.ci_high == 0.1
    with pytest.raises(ValueError, match="no values"):
        estimate([])
    with pytest.raises(ValueError, match="shorter"):
        paired_difference([1, 2], [1])


async def test_runs_are_repeatable_and_memory_helps(database):
    settings = Settings(_env_file=None, database_url=database)
    engine = create_engine(database)
    config = EvaluationConfig(seeds=[3], configurations=["no_memory", "raw", "rem"], sessions=8)
    try:
        sessions = create_session_factory(engine)
        first, second = [await run_benchmark(sessions, settings, config) for _ in range(2)]
    finally:
        await engine.dispose()
    for results in (first, second):
        for by_seed in results.values():
            by_seed[3].pop("sleep_latency_ms")
    assert first == second
    assert first["rem"][3]["task_success"] > first["no_memory"][3]["task_success"]
    assert first["no_memory"][3]["retrieval_recall"] is None
    assert len(first["rem"][3]["storage_growth"]) == 8
    summary = summarize(config, first)
    assert set(summary["versus_raw"]) == {"no_memory", "rem"}
    assert len(to_csv(first).splitlines()) == 4
