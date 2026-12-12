"""Structured exceptions. The API maps ``status`` and ``code`` onto error responses."""

from typing import Any


class RemError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class NotFoundError(RemError):
    status = 404
    code = "not_found"


class ValidationFailedError(RemError):
    status = 422
    code = "validation_failed"


class ConflictError(RemError):
    status = 409
    code = "conflict"


class ProtectedMemoryError(RemError):
    status = 409
    code = "protected_memory"


class AuthenticationError(RemError):
    status = 401
    code = "unauthenticated"


class PermissionDeniedError(RemError):
    status = 403
    code = "permission_denied"


class RateLimitedError(RemError):
    status = 429
    code = "rate_limited"


class ProviderError(RemError):
    """An LLM or embedding provider failed."""

    status = 502
    code = "provider_error"


class InvalidModelOutputError(ProviderError):
    """The model answered, but not with data that satisfies the schema."""

    code = "invalid_model_output"


class LeaseLostError(RemError):
    """Another worker took over this job; the current one must not commit."""

    status = 409
    code = "lease_lost"


class CycleCancelledError(RemError):
    status = 409
    code = "cycle_cancelled"
