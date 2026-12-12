"""Asynchronous client."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from types import TracebackType
from typing import Any, Self
from urllib.parse import quote

import httpx

from rem._requests import Call, backoff, compact, experience, raise_for_error, should_retry
from rem.errors import RemConnectionError, RemTimeoutError, SleepFailedError
from rem.models import (
    EventType,
    Experience,
    Memory,
    MemoryType,
    MemoryVersion,
    Outcome,
    RecallResult,
    Session,
    SleepReport,
)

log = logging.getLogger("rem")
DEFAULT_SESSION = "default"


class REM:
    """Memory of one agent.

    >>> async with REM("http://localhost:8000", agent_id="coding-agent", api_key="...") as memory:
    ...     await memory.remember("Approach B fixed the migration issue.")
    """

    def __init__(
        self,
        api_url: str = "http://localhost:8000",
        agent_id: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.agent_id, self.max_retries = agent_id, max_retries
        self.session_id: str | None = None
        self._http = httpx.AsyncClient(
            base_url=f"{api_url.rstrip('/')}/api/v1",
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            params={"agent_id": agent_id} if agent_id else {},
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.aclose()

    # Writing

    async def record(
        self,
        event_type: EventType,
        content: str,
        *,
        session_id: str | None = None,
        source: str = "agent",
        task: str | None = None,
        approach: str | None = None,
        outcome: Outcome | None = None,
        importance: float | None = None,
        metadata: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> Experience:
        """Record something that happened. ``task``, ``approach`` and ``outcome`` let REM learn procedures."""
        body = experience(
            content,
            session_id or self.session_id or DEFAULT_SESSION,
            event_type,
            source=source,
            task=task,
            approach=approach,
            outcome=outcome,
            importance=importance,
            metadata=metadata,
            occurred_at=occurred_at,
            idempotency_key=idempotency_key,
        )
        data = await self._send(Call("POST", "/experiences", body))
        return Experience.model_validate(data["experience"])

    async def record_many(self, experiences: Sequence[dict[str, Any]]) -> list[Experience]:
        """Record up to 500 events in one transaction. Each dict takes the arguments of ``record``."""
        default = self.session_id or DEFAULT_SESSION
        items = [experience(**{"session_id": default, **x}) for x in experiences]
        data = await self._send(Call("POST", "/experiences/batch", {"experiences": items}))
        return [Experience.model_validate(r["experience"]) for r in data["results"]]

    async def remember(
        self,
        content: str,
        memory_type: MemoryType = "episodic",
        *,
        importance: float | None = None,
        metadata: dict[str, Any] | None = None,
        protected: bool = False,
    ) -> str:
        """Remember something and return its ID.

        Episodic memories are recorded as experiences, so sleep can learn from them. Semantic and procedural
        memories, and protected ones, are stored as given.
        """
        if memory_type == "episodic" and not protected:
            stored = await self.record("observation", content, importance=importance, metadata=metadata)
            return stored.id
        body = compact(
            content=content,
            memory_type=memory_type,
            importance=importance,
            metadata=metadata,
            protected=protected,
        )
        data = await self._send(Call("POST", "/memories", body, repeatable=False))
        return Memory.model_validate(data).id

    # Reading

    async def recall(
        self,
        query: str,
        limit: int = 5,
        *,
        memory_types: Sequence[MemoryType] | None = None,
        min_confidence: float = 0.0,
        observed_after: datetime | None = None,
        metadata: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
    ) -> RecallResult:
        """Find relevant memories. Use ``result.as_context()`` to put them into a prompt safely."""
        filters = compact(
            types=list(memory_types) if memory_types else None,
            min_confidence=min_confidence,
            observed_after=observed_after,
            metadata=metadata,
        )
        body = {"query": query, "limit": limit, "filters": filters, "retrieval": retrieval or {}}
        return RecallResult.model_validate(await self._send(Call("POST", "/memory/recall", body)))

    async def get(self, memory_id: str) -> Memory:
        return Memory.model_validate(await self._send(Call("GET", f"/memories/{memory_id}")))

    async def history(self, memory_id: str) -> list[MemoryVersion]:
        data = await self._send(Call("GET", f"/memories/{memory_id}/history"))
        return [MemoryVersion.model_validate(v) for v in data]

    async def memories(self, *, page_size: int = 100, **filters: Any) -> AsyncIterator[Memory]:
        """Iterate over all memories, fetching pages as needed."""
        cursor = None
        while True:
            params = compact(limit=page_size, cursor=cursor, **filters)
            page = await self._send(Call("GET", "/memories", params=params))
            for item in page["items"]:
                yield Memory.model_validate(item)
            cursor = page["next_cursor"]
            if cursor is None:
                return

    async def archive(self, memory_id: str, reason: str) -> Memory:
        call = Call("POST", f"/memories/{memory_id}/archive", {"reason": reason})
        return Memory.model_validate(await self._send(call))

    async def restore(self, memory_id: str, reason: str) -> Memory:
        call = Call("POST", f"/memories/{memory_id}/restore", {"reason": reason}, repeatable=False)
        return Memory.model_validate(await self._send(call))

    # Sessions

    async def start_session(self, session_id: str) -> Session:
        """Start a session. Later calls belong to it until ``end_session``."""
        data = await self._send(Call("POST", "/sessions", {"session_id": session_id}))
        self.session_id = session_id
        return Session.model_validate(data)

    async def end_session(self, session_id: str | None = None, outcome: Outcome | None = None) -> Session:
        target = session_id or self.session_id
        if target is None:
            raise ValueError("no session is active; pass session_id")
        data = await self._send(
            Call("POST", f"/sessions/{quote(target, safe='')}/end", compact(outcome=outcome))
        )
        if target == self.session_id:
            self.session_id = None
        return Session.model_validate(data)

    @asynccontextmanager
    async def session(self, session_id: str) -> AsyncIterator[Self]:
        """Run a block as one session. An exception ends it as a failure."""
        await self.start_session(session_id)
        try:
            yield self
        except BaseException:
            await self.end_session(session_id, "failure")
            raise
        await self.end_session(session_id)

    # Sleep

    async def sleep(self, *, wait: bool = True, timeout: float = 600.0) -> SleepReport:  # noqa: ASYNC109
        """Start a sleep cycle, or join the active one, and by default wait for its report."""
        report = SleepReport.model_validate(await self._send(Call("POST", "/sleep", {})))
        if not wait:
            return report
        deadline, pause = time.monotonic() + timeout, 0.25
        while True:
            report = await self.sleep_report(report.id)
            if report.status == "completed":
                return report
            if report.finished:
                raise SleepFailedError(f"Sleep {report.id} {report.status}: {report.errors}")
            if time.monotonic() >= deadline:
                raise RemTimeoutError(f"Sleep {report.id} is still {report.status} after {timeout:.0f}s")
            await asyncio.sleep(pause)
            pause = min(pause * 1.5, 3.0)

    async def sleep_report(self, cycle_id: str) -> SleepReport:
        return SleepReport.model_validate(await self._send(Call("GET", f"/sleep/{cycle_id}")))

    async def cancel_sleep(self, cycle_id: str) -> SleepReport:
        call = Call("POST", f"/sleep/{cycle_id}/cancel", repeatable=False)
        return SleepReport.model_validate(await self._send(call))

    async def _send(self, call: Call) -> Any:
        attempt = 0
        while True:
            response: httpx.Response | None = None
            error: httpx.TransportError | None = None
            try:
                response = await self._http.request(
                    call.method, call.path, json=call.json, params=call.params
                )
            except httpx.TransportError as exc:
                error = exc
            if response is not None and response.is_success:
                return response.json()
            if attempt < self.max_retries and should_retry(call, response, error):
                delay = backoff(attempt, response)
                log.info("retrying %s %s in %.2fs", call.method, call.path, delay)
                await asyncio.sleep(delay)
                attempt += 1
                continue
            if isinstance(error, httpx.TimeoutException):
                raise RemTimeoutError(f"{call.method} {call.path} timed out") from error
            if response is None:
                raise RemConnectionError(f"Cannot reach REM: {error}") from error
            raise_for_error(response)
