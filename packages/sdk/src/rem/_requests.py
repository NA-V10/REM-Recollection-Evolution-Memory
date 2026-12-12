"""Request construction and response handling shared by both clients."""

import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from rem.errors import BY_STATUS, RemAPIError

_RETRY_STATUS = {429, 502, 503, 504}


@dataclass(frozen=True)
class Call:
    """One API call. ``repeatable`` calls are retried even if the server may have received them."""

    method: str
    path: str
    json: Any = None
    params: dict[str, Any] = field(default_factory=dict)
    repeatable: bool = True


def compact(**values: Any) -> dict[str, Any]:
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in values.items() if v is not None}


def experience(content: str, session_id: str, event_type: str, **fields: Any) -> dict[str, Any]:
    # The key makes retries safe: the server stores a re-delivered event once.
    key = fields.pop("idempotency_key", None) or uuid.uuid4().hex
    return compact(
        content=content, session_id=session_id, event_type=event_type, idempotency_key=key, **fields
    )


def raise_for_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        error = {}
    kind = BY_STATUS.get(response.status_code, RemAPIError)
    raise kind(
        response.status_code,
        error.get("code", "unknown"),
        error.get("message", "Unexpected response"),
        error.get("details") or {},
        error.get("request_id"),
    )


def should_retry(call: Call, response: httpx.Response | None, error: Exception | None) -> bool:
    if isinstance(error, httpx.ConnectError | httpx.ConnectTimeout):
        return True  # the request was never sent
    if error is not None:
        return call.repeatable
    assert response is not None
    if response.status_code == 429:
        return True  # refused before any work was done
    return call.repeatable and response.status_code in _RETRY_STATUS


def backoff(attempt: int, response: httpx.Response | None) -> float:
    header = response.headers.get("retry-after", "") if response is not None else ""
    if header.isdigit():
        return min(float(header), 60.0)
    delay: float = min(8.0, 0.25 * 2**attempt)
    return delay * random.uniform(0.5, 1.0)  # noqa: S311 - jitter
