"""Domain models for tools and their HTTP bindings."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuthMode(str, Enum):
    """How the gateway authenticates to a downstream tool.

    - ``none``        — the tool needs no credential.
    - ``delegated``   — the gateway stores a credential and injects it. The
                        credential is never returned by the read APIs.
    - ``passthrough`` — the caller supplies a credential per invocation and the
                        gateway forwards it without storing it.
    """

    NONE = "none"
    DELEGATED = "delegated"
    PASSTHROUGH = "passthrough"


class HttpBinding(BaseModel):
    """Describes how to reach a tool over HTTP."""

    method: str = "POST"
    url: str
    timeout_seconds: float = Field(default=30.0, gt=0)
    headers: dict[str, str] = Field(default_factory=dict)
    # Where and how an auth credential is placed when auth_mode != none.
    auth_header: str = "Authorization"
    auth_value_template: str = "Bearer {credential}"

    @field_validator("method")
    @classmethod
    def _method_supported(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError(f"unsupported HTTP method: {value}")
        return normalized

    @field_validator("url")
    @classmethod
    def _url_is_http(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return value


class ToolRegistration(BaseModel):
    """Payload accepted by the registration endpoints."""

    name: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    version: str = "0.1.0"
    description: str = Field(min_length=1, max_length=2000)
    capabilities: list[str] = Field(
        default_factory=list,
        description="Free-form capability tags used for dynamic resolution.",
    )
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    output_schema: dict[str, Any] | None = None
    auth_mode: AuthMode = AuthMode.NONE
    http: HttpBinding
    rate_limit_per_minute: int | None = Field(default=None, ge=1)
    # Only used when auth_mode == delegated. Stored separately, never echoed back.
    delegated_credential: str | None = None

    @field_validator("capabilities")
    @classmethod
    def _normalize_capabilities(cls, value: list[str]) -> list[str]:
        return sorted({c.strip().lower() for c in value if c.strip()})


class ToolSpec(BaseModel):
    """The canonical, stored description of a registered tool.

    This is what the read APIs return. It deliberately excludes any credential.
    """

    name: str
    version: str
    description: str
    capabilities: list[str]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    auth_mode: AuthMode
    http: HttpBinding
    rate_limit_per_minute: int | None
    registered_at: datetime = Field(default_factory=_utcnow)

    def to_mcp(self) -> dict[str, Any]:
        """Render this tool in the Model Context Protocol ``tools/list`` shape."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }
