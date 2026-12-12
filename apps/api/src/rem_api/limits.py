"""Rate limiting and request size limits."""

import logging
import time
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rem_engine.core.errors import RateLimitedError

log = logging.getLogger(__name__)
_WINDOW = 60


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int) -> None:
        """Count one request; raise ``RateLimitedError`` above the limit."""

    async def close(self) -> None: ...


class LocalRateLimiter:
    """Fixed one-minute windows in this process."""

    def __init__(self) -> None:
        self._window = 0
        self._counts: dict[str, int] = {}

    async def hit(self, key: str, limit: int) -> None:
        window = int(time.time()) // _WINDOW
        if window != self._window:
            self._window, self._counts = window, {}
        self._counts[key] = self._counts.get(key, 0) + 1
        _check(self._counts[key], limit)

    async def close(self) -> None:
        return None


class RedisRateLimiter:
    """The same windows shared by every API replica."""

    def __init__(self, url: str) -> None:
        self._redis: Redis = Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    async def hit(self, key: str, limit: int) -> None:
        name = f"rem:rate:{key}:{int(time.time()) // _WINDOW}"
        try:
            async with self._redis.pipeline() as pipe:
                pipe.incr(name)
                pipe.expire(name, _WINDOW * 2)
                count, _ = await pipe.execute()
        except (RedisError, OSError):
            log.warning("rate_limiter_unavailable")  # an outage here must not stop the API
            return
        _check(int(count), limit)

    async def close(self) -> None:
        await self._redis.aclose()


def _check(count: int, limit: int) -> None:
    if count > limit:
        retry = _WINDOW - int(time.time()) % _WINDOW
        raise RateLimitedError("Too many requests", retry_after_seconds=retry)


class BodySizeLimit:
    """Reject oversized bodies, including chunked ones that declare no length."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if not declared.isdigit() or int(declared) > self.max_bytes:
            return await self._reject(scope, receive, send)
        chunks: list[Message] = []
        size = 0
        while True:
            message = await receive()
            chunks.append(message)
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                return await self._reject(scope, receive, send)
            if message["type"] != "http.request" or not message.get("more_body"):
                break

        async def replay() -> Message:
            return chunks.pop(0) if chunks else await receive()

        await self.app(scope, replay, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        error = {
            "code": "request_too_large",
            "message": f"The limit is {self.max_bytes} bytes",
            "details": {},
        }
        await JSONResponse({"error": error}, status_code=413)(scope, receive, send)
