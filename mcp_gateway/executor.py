"""Secure execution of registered tools.

The executor is the only component that talks to downstream tools. It routes
each invocation to the right transport based on the tool's source:

  * ``http`` tools — a direct HTTP request, with auth delegation and timeout.
  * ``mcp`` tools  — a JSON-RPC ``tools/call`` against the owning MCP upstream.

Every transport-level failure is mapped onto a structured :class:`GatewayError`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import (
    ExecutionError,
    ExecutionTimeoutError,
    GatewayError,
    UpstreamError,
    ValidationError,
)
from .mcp_client import McpClient
from .models import AuthMode, ToolSource, ToolSpec
from .registry import SecretStore, UpstreamRegistry


@dataclass
class ExecutionOutcome:
    """The successful result of a tool invocation."""

    output: Any
    status_code: int
    latency_ms: float


class ToolExecutor:
    """Executes tools and normalizes their results and failures."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        secrets: SecretStore,
        mcp_client: McpClient,
        upstreams: UpstreamRegistry,
    ) -> None:
        self._http = http_client
        self._secrets = secrets
        self._mcp_client = mcp_client
        self._upstreams = upstreams

    async def execute(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        *,
        passthrough_credential: str | None = None,
    ) -> ExecutionOutcome:
        if spec.source is ToolSource.MCP:
            return await self._execute_mcp(spec, arguments)
        return await self._execute_http(spec, arguments, passthrough_credential)

    # --- MCP-backed tools --------------------------------------------------

    async def _execute_mcp(
        self, spec: ToolSpec, arguments: dict[str, Any]
    ) -> ExecutionOutcome:
        binding = spec.mcp
        if binding is None:
            raise ExecutionError(f"tool '{spec.name}' has no MCP binding")
        try:
            upstream = self._upstreams.get(binding.upstream_id)
        except GatewayError as exc:
            raise ExecutionError(
                f"tool '{spec.name}' references unknown upstream '{binding.upstream_id}'",
                details={"tool": spec.name},
            ) from exc

        started = time.perf_counter()
        result = await self._mcp_client.call_tool(
            upstream, binding.remote_tool_name, arguments
        )
        latency_ms = round((time.perf_counter() - started) * 1000, 2)

        if result.get("isError"):
            raise UpstreamError(
                f"MCP tool '{spec.name}' reported an error",
                details={"tool": spec.name, "content": result.get("content")},
            )

        # Prefer structured output when the upstream provides it.
        output = result.get("structuredContent")
        if output is None:
            output = result.get("content")
        return ExecutionOutcome(output=output, status_code=200, latency_ms=latency_ms)

    # --- HTTP-backed tools -------------------------------------------------

    def _build_headers(
        self, spec: ToolSpec, passthrough_credential: str | None
    ) -> dict[str, str]:
        binding = spec.http
        assert binding is not None  # guaranteed for source=http tools
        headers = dict(binding.headers)
        headers.setdefault("Accept", "application/json")

        if spec.auth_mode is AuthMode.DELEGATED:
            credential = self._secrets.get(spec.name)
            if credential is None:
                raise ExecutionError(
                    f"tool '{spec.name}' needs a delegated credential that is not configured",
                    details={"tool": spec.name},
                )
            headers[binding.auth_header] = binding.auth_value_template.format(
                credential=credential
            )
        elif spec.auth_mode is AuthMode.PASSTHROUGH:
            if not passthrough_credential:
                raise ValidationError(
                    f"tool '{spec.name}' requires a 'passthrough_credential'",
                    details={"tool": spec.name},
                )
            headers[binding.auth_header] = binding.auth_value_template.format(
                credential=passthrough_credential
            )
        return headers

    async def _execute_http(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
        passthrough_credential: str | None,
    ) -> ExecutionOutcome:
        binding = spec.http
        if binding is None:
            raise ExecutionError(f"tool '{spec.name}' has no HTTP binding")
        headers = self._build_headers(spec, passthrough_credential)

        request_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": binding.timeout_seconds,
        }
        if binding.method == "GET":
            request_kwargs["params"] = {k: str(v) for k, v in arguments.items()}
        else:
            request_kwargs["json"] = arguments

        started = time.perf_counter()
        try:
            response = await self._http.request(
                binding.method, binding.url, **request_kwargs
            )
        except httpx.TimeoutException as exc:
            raise ExecutionTimeoutError(
                f"tool '{spec.name}' timed out after {binding.timeout_seconds}s",
                details={"tool": spec.name},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(
                f"could not reach tool '{spec.name}'",
                details={"tool": spec.name, "reason": str(exc)},
            ) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)

        try:
            payload: Any = response.json()
        except ValueError:
            payload = response.text

        if response.status_code >= 400:
            raise UpstreamError(
                f"tool '{spec.name}' returned HTTP {response.status_code}",
                details={
                    "tool": spec.name,
                    "status_code": response.status_code,
                    "body": payload,
                },
            )

        return ExecutionOutcome(
            output=payload, status_code=response.status_code, latency_ms=latency_ms
        )
