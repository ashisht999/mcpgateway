"""End-to-end API tests driven through a real TestClient."""

from __future__ import annotations

import json

from tests.conftest import ADMIN, CALLER

WEATHER_TOOL = {
    "name": "weather",
    "version": "1.0.0",
    "description": "Returns the weather forecast for a city",
    "capabilities": ["weather"],
    "input_schema": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
        "additionalProperties": True,
    },
    "auth_mode": "none",
    "http": {"method": "POST", "url": "http://toolhost/echo"},
}


# --- auth ------------------------------------------------------------------


def test_health_is_public(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_missing_auth_is_rejected(client):
    assert client.get("/tools").status_code == 401


def test_invalid_key_is_rejected(client):
    resp = client.get("/tools", headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


def test_register_requires_admin_role(client):
    resp = client.post("/tools", json=WEATHER_TOOL, headers=CALLER)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


# --- registry --------------------------------------------------------------


def test_register_and_list_tool(client):
    resp = client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    assert resp.status_code == 201, resp.text
    listing = client.get("/tools", headers=CALLER).json()
    assert listing["count"] == 1
    assert listing["tools"][0]["name"] == "weather"


def test_duplicate_registration_conflicts(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    resp = client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "tool_already_exists"


def test_put_upserts_tool(client):
    assert client.put("/tools/weather", json=WEATHER_TOOL, headers=ADMIN).status_code == 200
    # second PUT replaces rather than conflicting
    assert client.put("/tools/weather", json=WEATHER_TOOL, headers=ADMIN).status_code == 200


def test_delete_tool(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    assert client.delete("/tools/weather", headers=ADMIN).status_code == 204
    assert client.get("/tools/weather", headers=CALLER).status_code == 404


def test_invalid_registration_payload_is_bad_request(client):
    bad = dict(WEATHER_TOOL, http={"method": "POST", "url": "ftp://nope"})
    resp = client.post("/tools", json=bad, headers=ADMIN)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "bad_request"


# --- discovery -------------------------------------------------------------


def test_resolve_by_capability_description(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    resp = client.post(
        "/tools/resolve",
        json={"description": "what is the weather forecast"},
        headers=CALLER,
    )
    assert resp.status_code == 200
    matches = resp.json()["matches"]
    assert matches and matches[0]["tool"]["name"] == "weather"


# --- invocation ------------------------------------------------------------


def test_invoke_tool_by_name(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    resp = client.post(
        "/tools/weather/invoke", json={"arguments": {"city": "Paris"}}, headers=CALLER
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["output"]["echoed"] == {"city": "Paris"}


def test_invoke_with_invalid_arguments_fails_validation(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    resp = client.post("/tools/weather/invoke", json={"arguments": {}}, headers=CALLER)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_invoke_by_capability(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)
    resp = client.post(
        "/invoke",
        json={
            "query": {"required_capabilities": ["weather"]},
            "arguments": {"city": "Tokyo"},
        },
        headers=CALLER,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["output"]["echoed"] == {"city": "Tokyo"}
    assert body["resolved_via"]


def test_invoke_by_capability_with_no_match(client):
    resp = client.post(
        "/invoke",
        json={"query": {"required_capabilities": ["unknown"]}, "arguments": {}},
        headers=CALLER,
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "no_capability_match"


def test_upstream_error_is_propagated(client):
    tool = dict(WEATHER_TOOL, name="boom", http={"method": "POST", "url": "http://toolhost/boom"})
    client.post("/tools", json=tool, headers=ADMIN)
    resp = client.post("/tools/boom/invoke", json={"arguments": {"city": "X"}}, headers=CALLER)
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "upstream_error"


# --- auth delegation -------------------------------------------------------


def test_delegated_credential_is_injected_and_not_leaked(client):
    tool = {
        "name": "secured",
        "version": "1.0.0",
        "description": "a tool that needs a delegated credential",
        "capabilities": ["secure"],
        "input_schema": {"type": "object"},
        "auth_mode": "delegated",
        "delegated_credential": "secret-token",
        "http": {"method": "POST", "url": "http://toolhost/needs-auth"},
    }
    resp = client.post("/tools", json=tool, headers=ADMIN)
    assert resp.status_code == 201, resp.text
    assert "delegated_credential" not in resp.json()  # credential never echoed back

    resp = client.post("/tools/secured/invoke", json={"arguments": {}}, headers=CALLER)
    assert resp.status_code == 200, resp.text
    assert resp.json()["output"]["ok"] is True


def test_delegated_mode_requires_a_credential(client):
    tool = {
        "name": "secured2",
        "version": "1.0.0",
        "description": "needs a credential but none supplied",
        "capabilities": [],
        "input_schema": {"type": "object"},
        "auth_mode": "delegated",
        "http": {"method": "POST", "url": "http://toolhost/needs-auth"},
    }
    assert client.post("/tools", json=tool, headers=ADMIN).status_code == 400


# --- rate limiting ---------------------------------------------------------


def test_rate_limit_is_enforced(client):
    tool = dict(
        WEATHER_TOOL,
        name="rl",
        rate_limit_per_minute=3,
        http={"method": "POST", "url": "http://toolhost/echo"},
    )
    client.post("/tools", json=tool, headers=ADMIN)
    codes = [
        client.post(
            "/tools/rl/invoke", json={"arguments": {"city": "A"}}, headers=CALLER
        ).status_code
        for _ in range(5)
    ]
    assert codes.count(200) == 3
    assert 429 in codes


# --- MCP compatibility -----------------------------------------------------


def test_mcp_initialize(client):
    resp = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, headers=CALLER
    )
    assert resp.status_code == 200
    assert resp.json()["result"]["serverInfo"]["name"] == "mcp-gateway"


def test_mcp_tools_list_and_call(client):
    client.post("/tools", json=WEATHER_TOOL, headers=ADMIN)

    listed = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=CALLER
    ).json()
    assert listed["result"]["tools"][0]["name"] == "weather"

    called = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "weather", "arguments": {"city": "Berlin"}},
        },
        headers=CALLER,
    ).json()
    result = called["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["echoed"] == {"city": "Berlin"}


def test_mcp_call_unknown_tool_reports_is_error(client):
    called = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ghost", "arguments": {}},
        },
        headers=CALLER,
    ).json()
    assert called["result"]["isError"] is True
