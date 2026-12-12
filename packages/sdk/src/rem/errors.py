"""Exceptions raised by the client."""

from typing import Any


class RemError(Exception):
    """Base class of every SDK error."""


class RemConnectionError(RemError):
    """The server could not be reached."""


class RemTimeoutError(RemError):
    """A request, or the wait for a sleep cycle, took too long."""


class SleepFailedError(RemError):
    """A sleep cycle ended without completing."""


class RemAPIError(RemError):
    """The server answered with an error."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any], request_id: str | None):
        super().__init__(f"{message} ({code}, HTTP {status}, request {request_id})")
        self.status, self.code, self.message = status, code, message
        self.details, self.request_id = details, request_id


class AuthenticationError(RemAPIError): ...


class PermissionDeniedError(RemAPIError): ...


class NotFoundError(RemAPIError): ...


class ConflictError(RemAPIError): ...


class InvalidRequestError(RemAPIError): ...


class RateLimitError(RemAPIError): ...


BY_STATUS: dict[int, type[RemAPIError]] = {
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    413: InvalidRequestError,
    422: InvalidRequestError,
    429: RateLimitError,
}
