"""Shared test fixtures.

The gateway is driven through a real ``TestClient``; downstream tools are
simulated with an ``httpx.MockTransport`` so no network is touched.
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
    return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def settings() -> GatewaySettings:
    return GatewaySettings(
        admin_keys="test-admin",
        caller_keys="test-caller",
        default_tool_rate_limit_per_minute=60,
        global_requests_per_minute=240,
    )


@pytest.fixture
def client(settings: GatewaySettings):
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_tool_host))
    app = create_app(settings, http_client=mock_client)
    with TestClient(app) as test_client:
        yield test_client
