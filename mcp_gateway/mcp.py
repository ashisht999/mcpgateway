"""Model Context Protocol (MCP) compatibility layer.

Exposes the registry as a JSON-RPC 2.0 endpoint that MCP clients understand,
supporting ``initialize``, ``tools/list`` and ``tools/call``. This lets an MCP
client treat the whole gateway as a single aggregated MCP server.
"""

from __future__ import annotations

import json
from typing import Any

from . import __version__
from .errors import GatewayError

# MCP revision this gateway advertises.
PROTOCOL_VERSION = "2025-06-18"


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


async def handle_mcp_request(payload: Any, components: Any, principal: Any) -> dict[str, Any]:
    """Dispatch a single JSON-RPC request against the gateway components."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _error(None, -32600, "invalid JSON-RPC 2.0 request")

    request_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}

    if method == "initialize":
        return _result(
            request_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "mcp-gateway", "version": __version__},
            },
        )

    if method == "ping" or (isinstance(method, str) and method.startswith("notifications/")):
        return _result(request_id, {})

    if method == "tools/list":
        return _result(
            request_id, {"tools": [t.to_mcp() for t in components.registry.list()]}
        )

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not name:
            return _error(request_id, -32602, "params.name is required")
        try:
            spec = components.registry.get(name)
            per_minute = (
                spec.rate_limit_per_minute
                or components.settings.default_tool_rate_limit_per_minute
            )
            components.rate_limiter.check(f"{principal.key_id}:{name}", per_minute)
            from .validation import validate_arguments

            validate_arguments(spec, arguments)
            outcome = await components.executor.execute(spec, arguments)
        except GatewayError as exc:
            # MCP convention: tool-level failures are reported in the result
            # with isError=true, not as a JSON-RPC protocol error.
            return _result(
                request_id,
                {"content": [{"type": "text", "text": exc.message}], "isError": True},
            )

        text = (
            outcome.output
            if isinstance(outcome.output, str)
            else json.dumps(outcome.output)
        )
        return _result(
            request_id,
            {"content": [{"type": "text", "text": text}], "isError": False},
        )

    return _error(request_id, -32601, f"method not found: {method}")
