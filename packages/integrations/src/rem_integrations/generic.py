"""Helpers for agents written in plain Python.

Memory is an aid, not a dependency: if REM is unreachable these helpers log a warning and the agent goes on.
"""

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from rem import REM, RemError
from rem.models import EventType

log = logging.getLogger("rem.integrations")


async def recall_context(memory: REM, query: str, limit: int = 5) -> str:
    """Relevant memories as a fenced prompt block, or an empty string."""
    if not query.strip():
        return ""
    try:
        return (await memory.recall(query[:5000], limit=limit)).as_context()
    except RemError as exc:
        log.warning("recall failed: %s", exc)
        return ""


async def record_safely(memory: REM, event_type: EventType, content: str, **fields: Any) -> None:
    """Record an event without ever failing the agent."""
    if not content.strip():
        return
    try:
        await memory.record(event_type, content[:50_000], **fields)
    except RemError as exc:
        log.warning("recording %s failed: %s", event_type, exc)


def with_memory(
    memory: REM, *, task: str | None = None, limit: int = 5
) -> Callable[[Callable[[str, str], Awaitable[str]]], Callable[[str], Awaitable[str]]]:
    """Give ``async def agent(prompt, memories) -> str`` long-term memory.

    The wrapped agent takes only the prompt. The exchange and its outcome are recorded; an exception is
    recorded as a failure and raised again.
    """

    def decorate(agent: Callable[[str, str], Awaitable[str]]) -> Callable[[str], Awaitable[str]]:
        @functools.wraps(agent)
        async def run(prompt: str) -> str:
            context = await recall_context(memory, prompt, limit)
            await record_safely(memory, "user_message", prompt, source="user")
            try:
                answer = await agent(prompt, context)
            except Exception as exc:
                text = f"{type(exc).__name__} while answering: {prompt[:500]}"
                await record_safely(memory, "task_outcome", text, task=task, outcome="failure")
                raise
            await record_safely(memory, "agent_response", answer, task=task, outcome="success")
            return answer

        return run

    return decorate
