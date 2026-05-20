"""Tests for MCP upstream registration and tool auto-discovery."""

from __future__ import annotations

from tests.conftest import ADMIN, CALLER

UPSTREAM = {"id": "srv", "url": "http://toolhost/mcpserver"}


def test_register_upstream_imports_its_tools(client):
    resp = client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    assert resp.status_code == 201, resp.text
    upstream = resp.json()
    assert upstream["tool_count"] == 2
    assert upstream["last_sync_error"] is None

    names = {t["name"] for t in client.get("/tools", headers=CALLER).json()["tools"]}
    assert {"srv.add", "srv.greet"} <= names


def test_register_upstream_requires_admin(client):
    assert client.post("/upstreams", json=UPSTREAM, headers=CALLER).status_code == 403


def test_imported_mcp_tool_is_invocable(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    resp = client.post(
        "/tools/srv.add/invoke", json={"arguments": {"a": 2, "b": 3}}, headers=CALLER
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["output"] == [{"type": "text", "text": "5"}]


def test_imported_mcp_tool_is_discoverable(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    resp = client.post(
        "/tools/resolve", json={"description": "add two numbers"}, headers=CALLER
    )
    assert resp.status_code == 200
    assert any(m["tool"]["name"] == "srv.add" for m in resp.json()["matches"])


def test_invoke_by_capability_routes_to_mcp_tool(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    resp = client.post(
        "/invoke",
        json={"query": {"description": "greet a person"}, "arguments": {"name": "Sam"}},
        headers=CALLER,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["output"] == [{"type": "text", "text": "hello Sam"}]


def test_refresh_upstream_resyncs(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    resp = client.post("/upstreams/srv/refresh", headers=ADMIN)
    assert resp.status_code == 200
    assert resp.json()["tool_count"] == 2


def test_delete_upstream_removes_its_tools(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    assert client.delete("/upstreams/srv", headers=ADMIN).status_code == 204
    assert client.get("/tools", headers=CALLER).json()["count"] == 0
    assert client.get("/upstreams/srv", headers=CALLER).status_code == 404


def test_unreachable_upstream_records_error_but_still_registers(client):
    resp = client.post(
        "/upstreams", json={"id": "dead", "url": "http://toolhost/deadmcp"}, headers=ADMIN
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["tool_count"] == 0
    assert body["last_sync_error"]


def test_duplicate_upstream_conflicts(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    resp = client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "upstream_already_exists"


def test_gateway_mcp_endpoint_aggregates_imported_tools(client):
    client.post("/upstreams", json=UPSTREAM, headers=ADMIN)
    listed = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=CALLER
    ).json()
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"srv.add", "srv.greet"} <= names
