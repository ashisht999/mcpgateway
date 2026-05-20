"""Tests that registry state survives a gateway restart via the SQLite store."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from mcp_gateway.app import create_app
from mcp_gateway.config import GatewaySettings
from tests.conftest import ADMIN, CALLER, _mock_tool_host
from tests.test_api import WEATHER_TOOL


def _make_app(db_path: str):
    """Build a fresh app instance backed by a given SQLite file."""
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_tool_host))
    settings = GatewaySettings(
        admin_keys="test-admin", caller_keys="test-caller", db_path=db_path
    )
    return create_app(settings, http_client=mock_client)


def test_registered_tool_survives_restart(tmp_path):
    db_path = str(tmp_path / "gateway.db")

    with TestClient(_make_app(db_path)) as client:
        assert client.post("/tools", json=WEATHER_TOOL, headers=ADMIN).status_code == 201

    # A brand-new app instance, same database file.
    with TestClient(_make_app(db_path)) as client:
        listing = client.get("/tools", headers=CALLER).json()
        assert listing["count"] == 1
        assert listing["tools"][0]["name"] == "weather"


def test_upstream_and_imported_tools_survive_restart(tmp_path):
    db_path = str(tmp_path / "gateway.db")

    with TestClient(_make_app(db_path)) as client:
        resp = client.post(
            "/upstreams",
            json={"id": "srv", "url": "http://toolhost/mcpserver"},
            headers=ADMIN,
        )
        assert resp.status_code == 201, resp.text

    with TestClient(_make_app(db_path)) as client:
        assert client.get("/upstreams", headers=CALLER).json()["count"] == 1
        # Imported MCP tools are persisted alongside the upstream.
        assert client.get("/tools", headers=CALLER).json()["count"] == 2
