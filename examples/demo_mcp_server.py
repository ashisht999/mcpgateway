"""A minimal MCP server over HTTP, used to demo upstream auto-discovery.

It speaks JSON-RPC 2.0 and implements ``initialize``, ``tools/list`` and
``tools/call`` — enough for the gateway to register it as an upstream and
import its tools automatically.

Run it with:
    uvicorn examples.demo_mcp_server:app --port 9002
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

app = FastAPI(title="Demo MCP Server")

_TOOLS = [
    {
        "name": "uppercase",
        "description": "Converts text to upper case",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "word_count",
        "description": "Counts the words in a piece of text",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    text = str(arguments.get("text", ""))
    if name == "uppercase":
        result = text.upper()
    elif name == "word_count":
        result = str(len(text.split()))
    else:
        return {"content": [{"type": "text", "text": f"unknown tool '{name}'"}], "isError": True}
    return {"content": [{"type": "text", "text": result}], "isError": False}


@app.post("/mcp")
async def mcp(request: Request) -> Response:
    message = await request.json()
    request_id = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}

    if method == "initialize":
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "demo-mcp-server", "version": "1.0.0"},
                },
            }
        )
    if isinstance(method, str) and method.startswith("notifications/"):
        return Response(status_code=202)
    if method == "tools/list":
        return JSONResponse(
            {"jsonrpc": "2.0", "id": request_id, "result": {"tools": _TOOLS}}
        )
    if method == "tools/call":
        result = _call_tool(params.get("name", ""), params.get("arguments") or {})
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result})

    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": f"method not found: {method}"},
        }
    )
