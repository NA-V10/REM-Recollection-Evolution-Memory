"""Synthetic multi-session scenarios with a known ground truth at every point in time."""

import random
from typing import Literal

from pydantic import BaseModel

from rem_engine.core.enums import EventType

DATASET = "multi-session-v1"

_SERVICES = ["billing", "checkout", "search", "ledger", "gateway", "reports", "inventory", "identity"]
_ATTRIBUTES = {
    "port": ["5432", "6543", "7001", "8088", "9200", "4317"],
    "region": ["us-east-1", "eu-west-1", "ap-south-1", "sa-east-1", "us-west-2"],
    "owner": ["alice", "bruno", "chen", "divya", "emeka", "farah"],
    "database": ["postgres", "mysql", "cassandra", "mongodb", "sqlite"],
    "timeout": ["30s", "45s", "90s", "120s", "300s"],
}
_PROCEDURES = {
    "schema migration": ["alter in place", "expand and contract", "dump and restore", "shadow table"],
    "flaky test": ["rerun suite", "isolate fixtures", "increase timeout", "mock clock"],
    "memory leak": ["restart nightly", "heap snapshot", "raise limits", "disable cache"],
    "certificate renewal": ["manual upload", "acme client", "extend expiry", "proxy bypass"],
    "slow query": ["add index", "bigger instance", "query cache", "rewrite join"],
}
_STATEMENTS = [
    "The {attribute} of {service} is {value}.",
    "{Service} {attribute} is {value}.",
    "Note: the {attribute} of {service} is {value}.",
]
_UPDATES = [
    "The {attribute} of {service} is now {value}.",
    "The {attribute} of {service} was changed to {value}.",
]
_CHATTER = [
    "Reviewed the {service} dashboard and nothing looked unusual.",
    "Someone asked about the {attribute} of {service} but nobody answered.",
    "The weekly sync covered {service} hiring and the offsite.",
    "Opened a ticket to document {service} {attribute} settings later.",
    "Read through {service} logs while waiting for the {procedure} discussion.",
    "Lunch was late because the {service} demo ran over.",
    "Updated the wiki page that lists every {attribute} convention.",
]
_WHY = ["it caused downtime", "the checks rejected it", "the problem came back", "it timed out"]


class Event(BaseModel):
    event_type: EventType
    source: str
    content: str
    key: str | None = None  # gold label; kept by the runner and never shown to the memory system


class Question(BaseModel):
    key: str
    attribute: str
    service: str
    candidates: list[str]


class Task(BaseModel):
    id: str
    kind: Literal["fact", "procedure", "multi"]
    category: str
    questions: list[Question] = []
    procedure: str | None = None
    approaches: list[str] = []
    why: str = ""


class ScenarioSession(BaseModel):
    id: str
    events: list[Event]
    tasks: list[Task]
    facts: dict[str, str]  # ground truth from this session on
    procedures: dict[str, str]


class Scenario(BaseModel):
    dataset: str
    seed: int
    sessions: list[ScenarioSession]
    questions: dict[str, Question]
    approaches: dict[str, list[str]]


class _Fact(BaseModel):
    question: Question
    category: str
    value: str
    old_value: str | None = None
    wrong_value: str | None = None
    change_at: int | None = None


def generate(seed: int, sessions: int = 12) -> Scenario:
    """Build the scenario for one seed. The same arguments always give the same scenario."""
    if sessions < 8:
        raise ValueError("a scenario needs at least 8 sessions")
    rng = random.Random(f"{DATASET}:{seed}:{sessions}")  # noqa: S311 - reproducibility, not security
    facts = _facts(rng, sessions)
    names = rng.sample(sorted(_PROCEDURES), 4)
    correct = {n: rng.choice(_PROCEDURES[n]) for n in names}
    drifting = names[0]
    drift_at = sessions // 2 + 1
    later = rng.choice([a for a in _PROCEDURES[drifting] if a != correct[drifting]])

    result = []
    for i in range(sessions):
        events = [e for fact in facts for e in _fact_events(rng, fact, i)]
        events += [_chatter(rng) for _ in range(6)]
        rng.shuffle(events)
        truth = {f.question.key: f.old_value if f.change_at and i < f.change_at else f.value for f in facts}
        if i == drift_at:
            correct = {**correct, drifting: later}
        result.append(
            ScenarioSession(
                id=f"session-{i:02d}",
                events=events,
                tasks=_tasks(rng, i, facts, names),
                facts={k: v for k, v in truth.items() if v},
                procedures=dict(correct),
            )
        )
    return Scenario(
        dataset=DATASET,
        seed=seed,
        sessions=result,
        questions={f.question.key: f.question for f in facts},
        approaches={n: _PROCEDURES[n] for n in names},
    )


def _facts(rng: random.Random, sessions: int) -> list[_Fact]:
    pairs = rng.sample([(a, s) for a in sorted(_ATTRIBUTES) for s in _SERVICES], 10)
    categories = ["persistent"] * 4 + ["changing"] * 4 + ["conflicting"] * 2
    facts = []
    for (attribute, service), category in zip(pairs, categories, strict=True):
        first, second = rng.sample(_ATTRIBUTES[attribute], 2)
        question = Question(
            key=f"{attribute}/{service}",
            attribute=attribute,
            service=service,
            candidates=_ATTRIBUTES[attribute],
        )
        fact = _Fact(question=question, category=category, value=first)
        if category == "changing":
            fact.old_value, fact.value = first, second
            fact.change_at = rng.randint(sessions // 2 - 1, sessions // 2 + 1)
        elif category == "conflicting":
            fact.wrong_value = second
        facts.append(fact)
    return facts


def _say(rng: random.Random, templates: list[str], q: Question, value: str) -> Event:
    text = rng.choice(templates).format(
        attribute=q.attribute, service=q.service, Service=q.service.capitalize(), value=value
    )
    return Event(event_type=EventType.OBSERVATION, source="tool", content=text, key=q.key)


def _fact_events(rng: random.Random, fact: _Fact, i: int) -> list[Event]:
    q = fact.question
    if fact.category == "persistent":
        # Stated in the first two sessions, then only needed much later.
        return [_say(rng, _STATEMENTS, q, fact.value)] if i < 2 else []
    if fact.category == "changing":
        assert fact.change_at is not None and fact.old_value is not None
        if i < fact.change_at:
            return [_say(rng, _STATEMENTS, q, fact.old_value)]
        return [_say(rng, _UPDATES, q, fact.value)] if i == fact.change_at else []
    # Conflicting: one wrong, unhedged report in session 4 among correct ones.
    assert fact.wrong_value is not None
    if i == 4:
        return [_say(rng, _STATEMENTS, q, fact.wrong_value)]
    return [_say(rng, _STATEMENTS, q, fact.value)] if i in (0, 1, 2, 6) else []


def _chatter(rng: random.Random) -> Event:
    text = rng.choice(_CHATTER).format(
        service=rng.choice(_SERVICES),
        attribute=rng.choice(sorted(_ATTRIBUTES)),
        procedure=rng.choice(sorted(_PROCEDURES)),
    )
    return Event(event_type=EventType.OBSERVATION, source="agent", content=text)


def _tasks(rng: random.Random, i: int, facts: list[_Fact], names: list[str]) -> list[Task]:
    tasks = [
        Task(
            id=f"{i}-proc-{name}",
            kind="procedure",
            category="procedure",
            procedure=name,
            approaches=_PROCEDURES[name],
            why=rng.choice(_WHY),
        )
        for name in rng.sample(names, 2)
    ]
    if i < 3:
        return tasks
    for category in ("persistent", "changing", "conflicting"):
        fact = rng.choice([f for f in facts if f.category == category])
        tasks.append(
            Task(id=f"{i}-fact-{category}", kind="fact", category=category, questions=[fact.question])
        )
    pair = rng.sample([f for f in facts if f.category != "conflicting"], 2)
    tasks.append(Task(id=f"{i}-multi", kind="multi", category="multi", questions=[f.question for f in pair]))
    return tasks
