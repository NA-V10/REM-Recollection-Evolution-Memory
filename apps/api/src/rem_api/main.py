"""Application factory, middleware, error handling and health checks."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from rem_api.deps import State, StateDep
from rem_api.limits import BodySizeLimit, LocalRateLimiter, RedisRateLimiter
from rem_api.routes import agents, evaluations, experiences, governance, insight, memories, sleep
from rem_api.schemas import ErrorResponse
from rem_engine.core.clock import SystemClock
from rem_engine.core.config import Settings, get_settings
from rem_engine.core.db import create_engine, create_session_factory
from rem_engine.core.errors import RateLimitedError, RemError
from rem_engine.core.telemetry import HTTP_SECONDS, configure_telemetry, request_id
from rem_engine.governance.auth import ensure_bootstrap_key
from rem_engine.memory.providers import build_embedder

log = logging.getLogger("rem_api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url, settings.db_pool_size)
        state = State(
            settings=settings,
            engine=engine,
            sessions=create_session_factory(engine),
            clock=SystemClock(),
            embedder=build_embedder(settings),
            limiter=RedisRateLimiter(settings.redis_url) if settings.redis_url else LocalRateLimiter(),
        )
        if settings.bootstrap_api_key:
            async with state.sessions.begin() as db:
                await ensure_bootstrap_key(db, settings.bootstrap_api_key.get_secret_value())
        app.state.rem = state
        log.info("api_started")
        yield
        await state.limiter.close()
        await engine.dispose()
        log.info("api_stopped")

    app = FastAPI(
        title="REM",
        summary="The sleep engine for AI agents",
        version="0.1.0",
        lifespan=lifespan,
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 429)},
    )
    app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_bytes)
    app.middleware("http")(_observe)
    _add_error_handlers(app)
    for module in (agents, experiences, memories, sleep, evaluations, governance, insight):
        app.include_router(module.router, prefix="/api/v1")
    _add_operations(app)
    return app


async def _observe(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Attach a request ID and record latency. Query strings and headers are never logged."""
    rid = uuid.uuid4().hex
    token = request_id.set(rid)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        seconds = time.perf_counter() - started
        route = getattr(request.scope.get("route"), "path", "unmatched")
        HTTP_SECONDS.labels(request.method, route, status).observe(seconds)
        log.info(
            "request",
            extra={
                "method": request.method,
                "route": route,
                "status": status,
                "ms": round(seconds * 1000, 1),
            },
        )
        request_id.reset(token)


def _error(status: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    body = {"code": code, "message": message, "details": details or {}, "request_id": request_id.get()}
    return JSONResponse({"error": body}, status_code=status)


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RemError)
    async def _rem(_: Request, exc: RemError) -> JSONResponse:
        response = _error(exc.status, exc.code, exc.message, exc.details)
        if isinstance(exc, RateLimitedError):
            response.headers["Retry-After"] = str(exc.details.get("retry_after_seconds", 60))
        return response

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Inputs are left out: they may hold private content.
        problems = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()]
        return _error(422, "validation_failed", "The request is invalid", {"problems": problems})

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        return _error(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_error", exc_info=exc)
        return _error(500, "internal_error", "Something went wrong")


def _add_operations(app: FastAPI) -> None:
    @app.get("/health/live", tags=["operations"])
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["operations"])
    async def ready(state: StateDep) -> JSONResponse:
        try:
            async with state.sessions() as db:
                await db.execute(text("SELECT 1 FROM agents LIMIT 1"))
        except (SQLAlchemyError, OSError):
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def main() -> None:
    settings = get_settings()
    configure_telemetry(settings, "rem-api")
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=30,
    )


if __name__ == "__main__":
    main()
