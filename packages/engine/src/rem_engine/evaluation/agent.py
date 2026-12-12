"""The deterministic benchmark agent.

Every configuration uses this same policy. It sees only the text and date of recalled memories, never the gold
labels, the memory types or which configuration is running.
"""

import random
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from rem_engine.evaluation.scenario import Question, Task

Reader = Literal["latest", "confident"]

_GOOD = re.compile(r"'([^']+)' succeeded|use '([^']+)'")
_BAD = re.compile(r"'([^']+)' failed|avoid '([^']+)'")


@dataclass(frozen=True)
class ContextItem:
    text: str
    observed_at: datetime
    confidence: float


def answer_fact(question: Question, context: list[ContextItem], reader: Reader) -> str | None:
    """Answer from statements that name the service, the attribute and exactly one known value.

    ``latest`` trusts the newest statement. ``confident`` trusts the highest confidence, then the newest.
    """
    options = []
    for item in context:
        text = item.text.lower()
        if question.service not in text or question.attribute not in text:
            continue
        values = [v for v in question.candidates if re.search(rf"(?<![\w-]){re.escape(v)}(?![\w-])", text)]
        if len(values) == 1:
            trust = round(item.confidence, 1) if reader == "confident" else 0.0
            options.append((trust, item.observed_at, values[0]))
    return max(options)[2] if options else None


def choose_approach(task: Task, context: list[ContextItem], rng: random.Random) -> str:
    """Use what worked last, avoid what failed last, otherwise explore at random."""
    verdicts: dict[str, tuple[datetime, bool]] = {}
    for item in context:
        if f"'{task.procedure}'" not in item.text:
            continue
        for pattern, good in ((_GOOD, True), (_BAD, False)):
            for match in pattern.finditer(item.text):
                approach = match[1] or match[2]
                if approach in task.approaches:
                    known = verdicts.get(approach)
                    if known is None or item.observed_at >= known[0]:
                        verdicts[approach] = (item.observed_at, good)
    working = [(when, a) for a, (when, good) in verdicts.items() if good]
    if working:
        return max(working)[1]
    untried = [a for a in task.approaches if a not in verdicts]
    return rng.choice(untried or task.approaches)
