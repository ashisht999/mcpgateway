"""Shared test fixtures.

The gateway is driven through a real ``TestClient``; downstream tools and MCP
upstreams are simulated with an ``httpx.MockTransport`` so no network is used.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mcp_gateway.app import create_app
from mcp_gateway.config import GatewaySettings

ADMIN = {"Authorization": "Bearer test-admin"}
CALLER = {"Authorization": "Bearer test-caller"}

# Tools advertised by the simulated MCP server at http://toolhost/mcpserver.
_MCP_TOOLS = [
    {
        "name": "add",
        "description": "add two numbers",
        "inputSchema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
    {
        "name": "greet",
        "description": "greet a person by name",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        },
    },
]


def _mcp_server_response(message: dict) -> httpx.Response:
    request_id = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}

    if method == "initialize":
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock-mcp", "version": "1.0"},
                },
            },
            headers={"Mcp-Session-Id": "test-session"},
        )
    if isinstance(method, str) and method.startswith("notifications/"):
        return httpx.Response(202)
    if method == "tools/list":
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": request_id, "result": {"tools": _MCP_TOOLS}},
        )
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "add":
            text = str(args.get("a", 0) + args.get("b", 0))
        else:
            text = f"hello {args.get('name', 'world')}"
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            },
        )
    return httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": "method not found"},
        },
    )


def _mock_tool_host(request: httpx.Request) -> httpx.Response:
    """Stands in for downstream tool servers reachable at http://toolhost."""
    path = request.url.path
    if path == "/echo":
        body = json.loads(request.content or b"{}")
        return httpx.Response(200, json={"echoed": body})
    if path == "/boom":
        return httpx.Response(500, json={"error": "tool exploded"})
    if path == "/needs-auth":
        if request.headers.get("Authorization") != "Bearer secret-token":
            return httpx.Response(401, json={"error": "unauthorized"})
        return httpx.Response(200, json={"ok": True})
    if path == "/mcpserver":
        return _mcp_server_response(json.loads(request.content or b"{}"))
    if path == "/deadmcp":
        return httpx.Response(500, text="server is down")
    return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def settings() -> GatewaySettings:
    return GatewaySettings(
        admin_keys="test-admin",
        caller_keys="test-caller",
        default_tool_rate_limit_per_minute=60,
        global_requests_per_minute=240,
        db_path=":memory:",
    )


@pytest.fixture
def client(settings: GatewaySettings):
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_tool_host))
    app = create_app(settings, http_client=mock_client)
    with TestClient(app) as test_client:
        yield test_client
