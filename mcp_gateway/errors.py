"""Structured error types.

Every failure surfaced by the gateway is a :class:`GatewayError`. This gives
callers (and LLM agents) a stable, machine-readable error envelope instead of
ad-hoc HTTP status codes and free-text messages.
"""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Stable error codes returned in every error response."""

    UNAUTHORIZED = "unauthorized"
    FORBIDDEN = "forbidden"
    BAD_REQUEST = "bad_request"
    VALIDATION_ERROR = "validation_error"
    TOOL_NOT_FOUND = "tool_not_found"
    TOOL_ALREADY_EXISTS = "tool_already_exists"
    UPSTREAM_NOT_FOUND = "upstream_not_found"
    UPSTREAM_ALREADY_EXISTS = "upstream_already_exists"
    NO_CAPABILITY_MATCH = "no_capability_match"
    RATE_LIMITED = "rate_limited"
    EXECUTION_TIMEOUT = "execution_timeout"
    UPSTREAM_ERROR = "upstream_error"
    EXECUTION_ERROR = "execution_error"
    INTERNAL_ERROR = "internal_error"


class GatewayError(Exception):
    """Base class for all gateway failures.

    Subclasses set ``code`` and ``http_status``. The ``details`` mapping carries
    structured context that callers can act on programmatically.
    """

    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    http_status: int = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Render the canonical error envelope."""
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "details": self.details,
            }
        }


class UnauthorizedError(GatewayError):
    code = ErrorCode.UNAUTHORIZED
    http_status = 401


class ForbiddenError(GatewayError):
    code = ErrorCode.FORBIDDEN
    http_status = 403


class BadRequestError(GatewayError):
    code = ErrorCode.BAD_REQUEST
    http_status = 400


class ValidationError(GatewayError):
    code = ErrorCode.VALIDATION_ERROR
    http_status = 422


class ToolNotFoundError(GatewayError):
    code = ErrorCode.TOOL_NOT_FOUND
    http_status = 404


class ToolAlreadyExistsError(GatewayError):
    code = ErrorCode.TOOL_ALREADY_EXISTS
    http_status = 409


class UpstreamNotFoundError(GatewayError):
    code = ErrorCode.UPSTREAM_NOT_FOUND
    http_status = 404


class UpstreamAlreadyExistsError(GatewayError):
    code = ErrorCode.UPSTREAM_ALREADY_EXISTS
    http_status = 409


class NoCapabilityMatchError(GatewayError):
    code = ErrorCode.NO_CAPABILITY_MATCH
    http_status = 404


class RateLimitedError(GatewayError):
    code = ErrorCode.RATE_LIMITED
    http_status = 429


class ExecutionTimeoutError(GatewayError):
    code = ErrorCode.EXECUTION_TIMEOUT
    http_status = 504


class UpstreamError(GatewayError):
    code = ErrorCode.UPSTREAM_ERROR
    http_status = 502


class ExecutionError(GatewayError):
    code = ErrorCode.EXECUTION_ERROR
    http_status = 500
