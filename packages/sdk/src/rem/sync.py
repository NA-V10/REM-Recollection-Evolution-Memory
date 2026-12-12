"""Synchronous client.

It drives the asynchronous client on a private event loop in a background thread, so both behave identically
and it also works where a loop is already running, such as a notebook.
"""

import asyncio
import threading
from collections.abc import Coroutine, Iterator, Sequence
from contextlib import contextmanager
from types import TracebackType
from typing import Any, Self

from rem.client import REM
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


class SyncREM:
    """Blocking version of ``REM``. See that class for the meaning of each method."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._client = REM(*args, **kwargs)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="rem-client", daemon=True)
        self._thread.start()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._loop.is_closed():
            return
        self._run(self._client.close())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        self._loop.close()

    def _run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(work, self._loop).result()

    def record(self, event_type: EventType, content: str, **fields: Any) -> Experience:
        return self._run(self._client.record(event_type, content, **fields))

    def record_many(self, experiences: Sequence[dict[str, Any]]) -> list[Experience]:
        return self._run(self._client.record_many(experiences))

    def remember(self, content: str, memory_type: MemoryType = "episodic", **fields: Any) -> str:
        return self._run(self._client.remember(content, memory_type, **fields))

    def recall(self, query: str, limit: int = 5, **options: Any) -> RecallResult:
        return self._run(self._client.recall(query, limit, **options))

    def get(self, memory_id: str) -> Memory:
        return self._run(self._client.get(memory_id))

    def history(self, memory_id: str) -> list[MemoryVersion]:
        return self._run(self._client.history(memory_id))

    def memories(self, **filters: Any) -> list[Memory]:
        async def collect() -> list[Memory]:
            return [m async for m in self._client.memories(**filters)]

        return self._run(collect())

    def archive(self, memory_id: str, reason: str) -> Memory:
        return self._run(self._client.archive(memory_id, reason))

    def restore(self, memory_id: str, reason: str) -> Memory:
        return self._run(self._client.restore(memory_id, reason))

    def start_session(self, session_id: str) -> Session:
        return self._run(self._client.start_session(session_id))

    def end_session(self, session_id: str | None = None, outcome: Outcome | None = None) -> Session:
        return self._run(self._client.end_session(session_id, outcome))

    @contextmanager
    def session(self, session_id: str) -> Iterator[Self]:
        self.start_session(session_id)
        try:
            yield self
        except BaseException:
            self.end_session(session_id, "failure")
            raise
        self.end_session(session_id)

    def sleep(self, *, wait: bool = True, timeout: float = 600.0) -> SleepReport:
        return self._run(self._client.sleep(wait=wait, timeout=timeout))

    def sleep_report(self, cycle_id: str) -> SleepReport:
        return self._run(self._client.sleep_report(cycle_id))

    def cancel_sleep(self, cycle_id: str) -> SleepReport:
        return self._run(self._client.cancel_sleep(cycle_id))
