"""Summary statistics. The seed is the unit of replication: tasks inside one run are not independent."""

import random
import statistics
from collections.abc import Sequence

from pydantic import BaseModel

_RESAMPLES = 10_000


class Estimate(BaseModel):
    mean: float
    stdev: float
    ci_low: float
    ci_high: float
    n: int


def estimate(values: Sequence[float]) -> Estimate:
    """Mean with a 95 % percentile bootstrap interval."""
    if not values:
        raise ValueError("no values to summarise")
    rng = random.Random(0)  # noqa: S311 - reproducible resampling
    n = len(values)
    means = sorted(statistics.fmean(rng.choices(values, k=n)) for _ in range(_RESAMPLES)) if n > 1 else []
    return Estimate(
        mean=round(statistics.fmean(values), 4),
        stdev=round(statistics.stdev(values), 4) if n > 1 else 0.0,
        ci_low=round(means[int(0.025 * _RESAMPLES)] if means else values[0], 4),
        ci_high=round(means[int(0.975 * _RESAMPLES) - 1] if means else values[0], 4),
        n=n,
    )


def paired_difference(a: Sequence[float], b: Sequence[float]) -> Estimate:
    """``a - b`` over the same seeds."""
    return estimate([x - y for x, y in zip(a, b, strict=True)])
