"""Measures ingest, recall and sleep latency of one agent against a running REM.

    REM_API_KEY=... python benchmarks/latency.py --experiences 5000

Sleep is turned off for the agent while loading, and uses the rules instead of a paid model. The agent is
deleted afterwards.
"""

import argparse
import os
import random
import statistics
import time
import uuid

import httpx

from rem import SyncREM

THINGS = [f"{a}-{b}" for a in ("billing", "search", "ledger", "gateway", "orders") for b in range(40)]
ASPECTS = ["port", "region", "owner", "database", "timeout", "version", "quota", "schedule"]


def question(rng: random.Random) -> str:
    return f"The {rng.choice(ASPECTS)} of {rng.choice(THINGS)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiences", type=int, default=5000)
    parser.add_argument("--recalls", type=int, default=200)
    args = parser.parse_args()
    url, key = os.environ.get("REM_API_URL", "http://localhost:8000"), os.environ["REM_API_KEY"]
    agent, rng = f"latency-{uuid.uuid4().hex[:8]}", random.Random(0)  # noqa: S311
    admin = httpx.Client(
        base_url=f"{url}/api/v1",
        headers={"Authorization": f"Bearer {key}"},
        params={"agent_id": agent},
        timeout=120,
    )
    with SyncREM(url, agent, key, timeout=120) as memory:
        memory.start_session("load")
        try:
            admin.patch(
                "/config", json={"sleep": {"enabled": False}, "models": {"reflector": "rules"}}
            ).raise_for_status()
            started = time.perf_counter()
            for start in range(0, args.experiences, 500):
                memory.record_many(
                    [
                        {
                            "event_type": "observation",
                            "session_id": f"s{(start + i) // 50}",
                            "content": f"{question(rng)} is {rng.randrange(10**6)}.",
                        }
                        for i in range(min(500, args.experiences - start))
                    ]
                )
            rate = args.experiences / (time.perf_counter() - started)
            print(f"ingest: {rate:.0f} experiences/s in batches of 500")
            times = []
            for _ in range(args.recalls):
                started = time.perf_counter()
                memory.recall(f"What is {question(rng).lower()}?")
                times.append((time.perf_counter() - started) * 1000)
            cuts = statistics.quantiles(times, n=100)
            print(f"recall over {args.experiences}: p50 {cuts[49]:.0f} ms, p95 {cuts[94]:.0f} ms")
            print(memory.sleep())
        finally:
            admin.delete(f"/agents/{agent}", params={"agent_id": None}).raise_for_status()


if __name__ == "__main__":
    main()
