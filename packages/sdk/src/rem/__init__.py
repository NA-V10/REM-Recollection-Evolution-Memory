"""REM: the sleep engine for AI agents."""

from rem.client import REM
from rem.errors import (
    AuthenticationError,
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    RemAPIError,
    RemConnectionError,
    RemError,
    RemTimeoutError,
    SleepFailedError,
)
from rem.models import (
    Experience,
    Memory,
    MemoryVersion,
    RecalledMemory,
    RecallResult,
    Session,
    SleepReport,
)
from rem.sync import SyncREM

__all__ = [
    "REM",
    "AuthenticationError",
    "ConflictError",
    "Experience",
    "InvalidRequestError",
    "Memory",
    "MemoryVersion",
    "NotFoundError",
    "PermissionDeniedError",
    "RateLimitError",
    "RecallResult",
    "RecalledMemory",
    "RemAPIError",
    "RemConnectionError",
    "RemError",
    "RemTimeoutError",
    "Session",
    "SleepFailedError",
    "SleepReport",
    "SyncREM",
]
