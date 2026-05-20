"""A JSON-RPC client for talking to MCP servers over (streamable) HTTP.

This is the *outbound* side of MCP: the gateway acts as an MCP client to every
registered upstream server, so it can discover their tools and invoke them.
(:mod:`mcp_gateway.mcp` is the *inbound* side — the gateway as an MCP server.)
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from . import __version__
from .errors import ExecutionTimeoutError, GatewayError, UpstreamError
from .mcp import PROTOCOL_VERSION
from .models import AuthMode, McpUpstream
from .registry import SecretStore


class McpClient:
    """Performs the MCP handshake and JSON-RPC calls against an upstream."""

    def __init__(self, client: httpx.AsyncClient, secrets: SecretStore) -> None:
        self._client = client
        self._secrets = secrets

    def _base_headers(self, upstream: McpUpstream) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if upstream.auth_mode is AuthMode.DELEGATED:
            credential = self._secrets.get(f"upstream:{upstream.id}")
            if credential:
                headers[upstream.auth_header] = upstream.auth_value_template.format(
                    credential=credential
                )
        return headers

    @staticmethod
    def _parse(response: httpx.Response) -> dict[str, Any] | None:
        """Extract a JSON-RPC message from a plain-JSON or SSE response."""
        body = response.text
        if "text/event-stream" in response.headers.get("content-type", ""):
            for line in body.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    try:
                        return json.loads(line[5:].strip())
                    except ValueError:
                        continue
            return None
        if not body:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return None

    async def _post(
        self, upstream: McpUpstream, headers: dict[str, str], payload: dict[str, Any]
    ) -> httpx.Response:
        try:
            return await self._client.post(
                upstream.url, headers=headers, json=payload, timeout=upstream.timeout_seconds
            )
        except httpx.TimeoutException as exc:
            raise ExecutionTimeoutError(
                f"MCP upstream '{upstream.id}' timed out",
                details={"upstream": upstream.id},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(
                f"could not reach MCP upstream '{upstream.id}'",
                details={"upstream": upstream.id, "reason": str(exc)},
            ) from exc

    def _message(
        self, upstream: McpUpstream, response: httpx.Response, what: str
    ) -> dict[str, Any]:
        if response.status_code >= 400:
            raise UpstreamError(
                f"MCP upstream '{upstream.id}' {what} failed with HTTP {response.status_code}",
                details={"upstream": upstream.id},
            )
        message = self._parse(response)
        if message is None:
            raise UpstreamError(
                f"MCP upstream '{upstream.id}' returned an unparseable {what} response",
                details={"upstream": upstream.id},
            )
        if message.get("error"):
            raise UpstreamError(
                f"MCP upstream '{upstream.id}' returned an error for {what}",
                details={"upstream": upstream.id, "error": message["error"]},
            )
        return message

    async def _open_session(self, upstream: McpUpstream) -> dict[str, str]:
        """Run the MCP ``initialize`` handshake and return session headers."""
        headers = self._base_headers(upstream)
        response = await self._post(
            upstream,
            headers,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "mcp-gateway", "version": __version__},
                },
            },
        )
        self._message(upstream, response, "initialize")

        session_id = response.headers.get("mcp-session-id")
        if session_id:
            headers = {**headers, "Mcp-Session-Id": session_id}

        # The initialized notification is best-effort; failures are ignored.
        try:
            await self._post(
                upstream, headers, {"jsonrpc": "2.0", "method": "notifications/initialized"}
            )
        except GatewayError:
            pass
        return headers

    async def list_tools(self, upstream: McpUpstream) -> list[dict[str, Any]]:
        """Discover the tools exposed by an upstream via ``tools/list``."""
        headers = await self._open_session(upstream)
        response = await self._post(
            upstream, headers, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )
        message = self._message(upstream, response, "tools/list")
        return message.get("result", {}).get("tools", [])

    async def call_tool(
        self, upstream: McpUpstream, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Invoke a tool on an upstream via ``tools/call``."""
        headers = await self._open_session(upstream)
        response = await self._post(
            upstream,
            headers,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        message = self._message(upstream, response, "tools/call")
        return message.get("result", {})
