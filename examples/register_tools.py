"""Register the demo tools against a running gateway, then resolve and invoke.

Prerequisites — in two separate terminals:
    uvicorn examples.demo_tool_server:app --port 9001
    python -m mcp_gateway                         # the gateway, on :8080

Then run:
    python examples/register_tools.py
"""

from __future__ import annotations

import httpx

GATEWAY = "http://127.0.0.1:8080"
TOOL_HOST = "http://127.0.0.1:9001"
ADMIN = {"Authorization": "Bearer dev-admin-key"}
CALLER = {"Authorization": "Bearer dev-caller-key"}

WEATHER_TOOL = {
    "name": "weather",
    "description": "Returns the current weather forecast for a given city",
    "capabilities": ["weather", "forecast"],
    "input_schema": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
    "http": {"method": "POST", "url": f"{TOOL_HOST}/tools/weather"},
}

CALCULATOR_TOOL = {
    "name": "calculator",
    "description": "Performs basic arithmetic: add, subtract, multiply",
    "capabilities": ["math", "arithmetic"],
    "input_schema": {
        "type": "object",
        "properties": {
            "a": {"type": "number"},
            "b": {"type": "number"},
            "op": {"type": "string", "enum": ["add", "sub", "mul"]},
        },
        "required": ["a", "b", "op"],
    },
    "http": {"method": "POST", "url": f"{TOOL_HOST}/tools/calculator"},
}


def main() -> None:
    with httpx.Client(timeout=10.0) as client:
        # Register (PUT upserts, so this script is safe to re-run).
        for tool in (WEATHER_TOOL, CALCULATOR_TOOL):
            resp = client.put(
                f"{GATEWAY}/tools/{tool['name']}", json=tool, headers=ADMIN
            )
            resp.raise_for_status()
            print(f"registered: {tool['name']}")

        # Dynamic resolution: describe a need, let the gateway pick the tool.
        resp = client.post(
            f"{GATEWAY}/tools/resolve",
            json={"description": "what is the weather forecast in Paris"},
            headers=CALLER,
        )
        resp.raise_for_status()
        best = resp.json()["matches"][0]
        print(f"resolved -> {best['tool']['name']} (score={best['score']}, {best['reason']})")

        # Invoke directly by capability.
        resp = client.post(
            f"{GATEWAY}/invoke",
            json={
                "query": {"preferred_capabilities": ["weather"]},
                "arguments": {"city": "Paris"},
            },
            headers=CALLER,
        )
        resp.raise_for_status()
        print("weather result :", resp.json()["output"])

        resp = client.post(
            f"{GATEWAY}/tools/calculator/invoke",
            json={"arguments": {"a": 6, "b": 7, "op": "mul"}},
            headers=CALLER,
        )
        resp.raise_for_status()
        print("calculator result:", resp.json()["output"])


if __name__ == "__main__":
    main()
