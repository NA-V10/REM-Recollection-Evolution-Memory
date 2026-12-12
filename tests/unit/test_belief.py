import uuid
from datetime import UTC, datetime, timedelta

import pytest

from rem_engine.core.config import ConsolidationPolicy, MaturationPolicy, SleepPolicy
from rem_engine.core.enums import EvidenceStance, MemoryType, SleepTrigger
from rem_engine.sleep.belief import Belief, confidence
from rem_engine.sleep.plan import EvidenceRef
from rem_engine.sleep.worker import due_trigger

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def belief(support: int, against: int = 0, **fields) -> Belief:
    b = Belief(uuid.uuid4(), MemoryType.SEMANTIC, "x", NOW, NOW, **fields)
    for stance, n in ((EvidenceStance.SUPPORTS, support), (EvidenceStance.CONTRADICTS, against)):
        b.add(
            [
                EvidenceRef(experience_id=uuid.uuid4(), session_id=uuid.uuid4(), occurred_at=NOW)
                for _ in range(n)
            ],
            stance,
        )
    return b


def mature(b: Belief, **policy) -> Belief:
    b.mature(MaturationPolicy(**policy), ConsolidationPolicy(), NOW)
    return b


def test_confidence_rises_with_support_and_falls_with_conflict():
    assert confidence(1, 0) < confidence(3, 0) < confidence(9, 0) < 1
    assert confidence(3, 2) < confidence(3, 0)


@pytest.mark.parametrize(
    ("support", "against", "state"),
    [
        (1, 0, "provisional"),
        (2, 0, "developing"),
        (3, 0, "stable"),
        (3, 1, "developing"),
        (2, 5, "provisional"),
    ],
)
def test_states(support, against, state):
    assert mature(belief(support, against)).state == state


def test_conflict_hypothesis_and_age_block_stability():
    assert mature(belief(5, conflicted=True)).state == "developing"
    assert mature(belief(5, is_hypothesis=True)).state == "provisional"
    assert mature(belief(5), min_stable_age_hours=24).state == "developing"


def test_one_session_counts_once():
    b = belief(0)
    session = uuid.uuid4()
    refs = [EvidenceRef(experience_id=uuid.uuid4(), session_id=session, occurred_at=NOW) for _ in range(10)]
    b.add(refs, EvidenceStance.SUPPORTS)
    assert mature(b).state == "provisional"


def test_due_trigger():
    policy = SleepPolicy(experience_threshold=10, idle_minutes=30, interval_minutes=60)
    ago = lambda m: NOW - timedelta(minutes=m)  # noqa: E731
    assert due_trigger(policy, 10, NOW, NOW, NOW) is SleepTrigger.THRESHOLD
    assert due_trigger(policy, 1, ago(30), NOW, NOW) is SleepTrigger.IDLE
    assert due_trigger(policy, 0, ago(30), NOW, NOW) is None
    assert due_trigger(policy, 0, None, ago(60), NOW) is SleepTrigger.SCHEDULE
    assert due_trigger(policy.model_copy(update={"enabled": False}), 99, ago(99), ago(99), NOW) is None
