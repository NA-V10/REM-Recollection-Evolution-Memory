"""LangGraph nodes.

Example::

    graph.add_node("recall", recall_node(memory, query=lambda s: s["question"]))
    to_event = lambda s: {"event_type": "agent_response", "content": s["answer"]}
    graph.add_node("record", record_node(memory, to_event))
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from rem import REM
from rem_integrations.generic import recall_context, record_safely

State = Mapping[str, Any]
Event = dict[str, Any]


def recall_node(
    memory: REM, query: Callable[[State], str], *, key: str = "memories", limit: int = 5
) -> Callable[[State], Awaitable[dict[str, str]]]:
    """A node that writes relevant memories to ``state[key]`` as a fenced prompt block."""

    async def recall(state: State) -> dict[str, str]:
        return {key: await recall_context(memory, query(state), limit)}

    return recall


def record_node(
    memory: REM, events: Callable[[State], Event | list[Event] | None]
) -> Callable[[State], Awaitable[dict[str, Any]]]:
    """A node that records the events derived from the state. It does not change the state."""

    async def record(state: State) -> dict[str, Any]:
        found = events(state)
        for event in [found] if isinstance(found, dict) else found or []:
            await record_safely(memory, **event)
        return {}

    return record
