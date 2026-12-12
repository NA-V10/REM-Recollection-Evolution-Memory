"""An agent that learns which approach works, then uses it.

    REM_API_KEY=... python examples/quickstart.py

The agent here is a few lines of code, not a model: what it "knows" comes only from REM.
"""

import os

from rem import SyncREM

TASK = "schema migration"
APPROACHES = ["alter in place", "dump and restore", "expand and contract"]
WORKS = "expand and contract"


def do_task(memory: SyncREM) -> int:
    """Try approaches until one works. Returns the number of attempts."""
    recalled = " ".join(m.content for m in memory.recall(f"Which approach works for task '{TASK}'?"))
    # Approaches that memory recommends come first, and those it warns about come last.
    order = sorted(APPROACHES, key=lambda a: (f"use '{a}'" not in recalled, f"avoid '{a}'" in recalled))
    for attempt, approach in enumerate(order, 1):
        worked = approach == WORKS
        memory.record(
            "task_outcome",
            f"Approach '{approach}' {'succeeded' if worked else 'failed'} for task '{TASK}'.",
            task=TASK,
            approach=approach,
            outcome="success" if worked else "failure",
        )
        if worked:
            return attempt
    raise AssertionError("one approach always works")


def main() -> None:
    url = os.environ.get("REM_API_URL", "http://localhost:8000")
    with SyncREM(url, agent_id="quickstart", api_key=os.environ["REM_API_KEY"]) as memory:
        with memory.session("monday"):
            print(f"Monday: solved after {do_task(memory)} attempt(s)")
            memory.record("observation", "The region of staging is us-east-1.")
            memory.record("user_message", "Never deploy on Fridays.", source="user")
        print(memory.sleep())

        with memory.session("tuesday"):
            print(f"Tuesday: solved after {do_task(memory)} attempt(s)")
            memory.record("observation", "The region of staging is now eu-west-1.")
        print(memory.sleep())

        fact = memory.recall("Which region is staging in?")[0].memory
        print(f"Staging: {fact.content}")
        for version in memory.history(fact.id):
            print(f"  v{version.version} {version.change_type}: {version.content}")


if __name__ == "__main__":
    main()
