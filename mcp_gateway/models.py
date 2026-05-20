"""Domain models for tools, their bindings, and MCP upstreams."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuthMode(str, Enum):
    """How the gateway authenticates to a downstream tool or MCP upstream.

    - ``none``        — no credential needed.
    - ``delegated``   — the gateway stores a credential and injects it. The
                        credential is never returned by the read APIs.
    - ``passthrough`` — the caller supplies a credential per invocation and the
                        gateway forwards it without storing it. (Tools only.)
    """

    NONE = "none"
    DELEGATED = "delegated"
    PASSTHROUGH = "passthrough"


class ToolSource(str, Enum):
    """Where a registered tool comes from."""

    HTTP = "http"  # a plain HTTP endpoint registered directly
    MCP = "mcp"  # auto-imported from a registered MCP upstream server


class HttpBinding(BaseModel):
    """Describes how to reach an HTTP-backed tool."""

    method: str = "POST"
    url: str
    timeout_seconds: float = Field(default=30.0, gt=0)
    headers: dict[str, str] = Field(default_factory=dict)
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


class McpBinding(BaseModel):
    """Links an imported tool back to the MCP upstream that provides it."""

    upstream_id: str
    remote_tool_name: str  # the tool's name on the MCP server (un-namespaced)


class ToolRegistration(BaseModel):
    """Payload accepted by the HTTP-tool registration endpoints."""

    name: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    version: str = "0.1.0"
    description: str = Field(min_length=1, max_length=2000)
    capabilities: list[str] = Field(default_factory=list)
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    output_schema: dict[str, Any] | None = None
    auth_mode: AuthMode = AuthMode.NONE
    http: HttpBinding
    rate_limit_per_minute: int | None = Field(default=None, ge=1)
    delegated_credential: str | None = None

    @field_validator("capabilities")
    @classmethod
    def _normalize_capabilities(cls, value: list[str]) -> list[str]:
        return sorted({c.strip().lower() for c in value if c.strip()})


class ToolSpec(BaseModel):
    """The canonical, stored description of a registered tool.

    A tool is either HTTP-backed (``source=http``, ``http`` set) or imported
    from an MCP upstream (``source=mcp``, ``mcp`` set). Credentials are never
    part of this model.
    """

    name: str
    version: str
    description: str
    capabilities: list[str]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    auth_mode: AuthMode
    source: ToolSource = ToolSource.HTTP
    http: HttpBinding | None = None
    mcp: McpBinding | None = None
    rate_limit_per_minute: int | None
    registered_at: datetime = Field(default_factory=utcnow)

    def to_mcp(self) -> dict[str, Any]:
        """Render this tool in the Model Context Protocol ``tools/list`` shape."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class McpUpstreamRegistration(BaseModel):
    """Payload accepted by the MCP upstream registration endpoints."""

    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    url: str
    description: str = Field(default="", max_length=2000)
    auth_mode: AuthMode = AuthMode.NONE
    auth_header: str = "Authorization"
    auth_value_template: str = "Bearer {credential}"
    credential: str | None = None
    capability_tags: list[str] = Field(
        default_factory=list,
        description="Capability tags applied to every tool imported from this server.",
    )
    timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("url")
    @classmethod
    def _url_is_http(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return value

    @field_validator("capability_tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        return sorted({c.strip().lower() for c in value if c.strip()})


class McpUpstream(BaseModel):
    """A registered MCP server whose tools are auto-imported into the registry."""

    id: str
    url: str
    description: str = ""
    auth_mode: AuthMode = AuthMode.NONE
    auth_header: str = "Authorization"
    auth_value_template: str = "Bearer {credential}"
    capability_tags: list[str] = Field(default_factory=list)
    timeout_seconds: float = 30.0
    tool_count: int = 0
    last_synced_at: datetime | None = None
    last_sync_error: str | None = None
    registered_at: datetime = Field(default_factory=utcnow)
