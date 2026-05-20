# MCP Gateway

An open-source, **MCP-compatible tool orchestration server** for LLM agents.

The gateway sits between agents and the tools they use. It manages tool
**registration**, **discovery**, and **secure execution** — handling auth
delegation, request validation, rate limiting, and structured error
propagation along the way.

Its defining feature is a **dynamic routing layer**: instead of hardcoding tool
names, an agent *describes what it needs* and the gateway matches that
description against the capabilities of every registered tool.

---

## Why a gateway?

Wiring every agent directly to every tool does not scale: each agent has to
know tool URLs, hold credentials, re-implement validation, and handle failures
its own way. The gateway centralizes that:

| Concern                | Without a gateway            | With the gateway                          |
|------------------------|------------------------------|-------------------------------------------|
| Tool addressing        | Hardcoded URLs per agent     | Register once, resolve by capability      |
| Credentials            | Copied into every agent      | Delegated — stored once, injected by gateway |
| Input validation       | Re-implemented per agent     | JSON Schema enforced centrally            |
| Failure handling       | Ad-hoc, inconsistent         | One structured error envelope             |
| Abuse / cost control   | None                         | Per-caller, per-tool rate limiting        |

---

## Architecture

```
                 ┌──────────────────────────────────────────────┐
   LLM agent ───▶│                 MCP Gateway                   │
  (REST / MCP)   │                                               │
                 │   Auth ─▶ Rate limit ─▶ Validation ─▶ Executor │──▶ Tool A (HTTP)
                 │                  │                            │──▶ Tool B (HTTP)
                 │      Registry ◀───┴───▶ Capability Router      │──▶ Tool C (HTTP)
                 └──────────────────────────────────────────────┘
```

Request lifecycle for an invocation:

1. **Auth** — the `Authorization: Bearer <key>` header is resolved to a
   principal (`admin` or `caller`).
2. **Resolve** *(optional)* — for `/invoke`, the **capability router** scores
   every tool against the agent's description and picks the best match.
3. **Rate limit** — a token bucket is checked per `(caller, tool)`.
4. **Validation** — arguments are validated against the tool's JSON Schema.
5. **Execution** — the **executor** calls the tool over HTTP, injecting any
   delegated credential and enforcing the per-tool timeout.
6. **Result / error** — a successful result, or a structured `GatewayError`.

| Module | Responsibility |
|--------|----------------|
| [`config.py`](mcp_gateway/config.py)       | Environment-driven settings |
| [`models.py`](mcp_gateway/models.py)       | Tool & binding schemas |
| [`errors.py`](mcp_gateway/errors.py)       | Structured error types & codes |
| [`registry.py`](mcp_gateway/registry.py)   | In-memory tool & credential stores |
| [`router.py`](mcp_gateway/router.py)       | Dynamic capability-based resolution |
| [`auth.py`](mcp_gateway/auth.py)           | Bearer-token authentication |
| [`validation.py`](mcp_gateway/validation.py) | JSON Schema argument validation |
| [`rate_limit.py`](mcp_gateway/rate_limit.py) | Token-bucket rate limiting |
| [`executor.py`](mcp_gateway/executor.py)   | Secure HTTP tool execution + auth delegation |
| [`mcp.py`](mcp_gateway/mcp.py)             | JSON-RPC 2.0 MCP compatibility layer |
| [`routes.py`](mcp_gateway/routes.py)       | HTTP API surface |
| [`app.py`](mcp_gateway/app.py)             | Application wiring |

---

## Quick start

Requires Python 3.10+.

```bash
# 1. Install
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. Run the gateway (defaults to http://127.0.0.1:8080)
python -m mcp_gateway          # or: mcp-gateway

# 3. In another terminal, run the demo tool server
uvicorn examples.demo_tool_server:app --port 9001

# 4. Register the demo tools and exercise them
python examples/register_tools.py
```

Interactive API docs are served at <http://127.0.0.1:8080/docs>.

> The gateway ships with **development API keys** (`dev-admin-key`,
> `dev-caller-key`) and logs a warning when they are in use. Set
> `MCP_GATEWAY_ADMIN_KEYS` / `MCP_GATEWAY_CALLER_KEYS` before exposing it.

---

## API

All endpoints require `Authorization: Bearer <api-key>` except `/health`.
Registering and deleting tools requires an **admin** key.

| Method & path             | Role   | Purpose |
|---------------------------|--------|---------|
| `GET  /health`            | public | Liveness + registered tool count |
| `POST /tools`             | admin  | Register a new tool (409 if it exists) |
| `PUT  /tools/{name}`      | admin  | Create or replace a tool |
| `GET  /tools`             | caller | List registered tools |
| `GET  /tools/{name}`      | caller | Fetch one tool spec |
| `DELETE /tools/{name}`    | admin  | Unregister a tool |
| `POST /tools/resolve`     | caller | Dynamic capability resolution |
| `POST /tools/{name}/invoke` | caller | Invoke a tool by name |
| `POST /invoke`            | caller | Resolve by capability, then invoke |
| `POST /mcp`               | caller | JSON-RPC 2.0 MCP endpoint |

### Register a tool

```bash
curl -X POST http://127.0.0.1:8080/tools \
  -H "Authorization: Bearer dev-admin-key" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "weather",
    "description": "Returns the current weather forecast for a city",
    "capabilities": ["weather", "forecast"],
    "input_schema": {
      "type": "object",
      "properties": {"city": {"type": "string"}},
      "required": ["city"]
    },
    "http": {"method": "POST", "url": "http://127.0.0.1:9001/tools/weather"}
  }'
```

### Dynamic tool resolution

The agent describes a need; the gateway returns ranked candidates with a score
and a human-readable reason — no tool name required.

```bash
curl -X POST http://127.0.0.1:8080/tools/resolve \
  -H "Authorization: Bearer dev-caller-key" \
  -H "Content-Type: application/json" \
  -d '{"description": "I need the weather forecast for a city"}'
```

```jsonc
{
  "matches": [
    {
      "tool": { "name": "weather", "...": "..." },
      "score": 0.27,
      "reason": "description overlap ['city', 'forecast', 'weather']"
    }
  ]
}
```

A query has three signals: `required_capabilities` (a hard filter),
`preferred_capabilities` (soft tag overlap), and a free-text `description`
(token overlap). Scores combine all three into a `0..1` value.

### Invoke by capability

`/invoke` resolves *and* runs the best match in one call:

```bash
curl -X POST http://127.0.0.1:8080/invoke \
  -H "Authorization: Bearer dev-caller-key" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {"preferred_capabilities": ["weather"]},
    "arguments": {"city": "Paris"}
  }'
```

### MCP endpoint

`POST /mcp` speaks JSON-RPC 2.0 and implements `initialize`, `tools/list`, and
`tools/call`, so any MCP client can treat the whole gateway as a single
aggregated MCP server.

```bash
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Authorization: Bearer dev-caller-key" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}'
```

---

## Auth delegation

A tool's `auth_mode` controls how the gateway authenticates *to that tool*:

- **`none`** — the tool needs no credential.
- **`delegated`** — supply `delegated_credential` at registration. The gateway
  stores it in a secret store and injects it on every call. It is **never**
  returned by any read API.
- **`passthrough`** — the caller supplies `passthrough_credential` per
  invocation; the gateway forwards it without storing it.

The header and format are configurable per tool via `http.auth_header` and
`http.auth_value_template` (default: `Authorization: Bearer {credential}`).

This is distinct from **gateway-edge auth** (the API keys that authorize calls
*to* the gateway).

---

## Structured errors

Every failure returns the same envelope with a stable, machine-readable `code`:

```json
{
  "error": {
    "code": "validation_error",
    "message": "arguments do not match the input schema for tool 'weather'",
    "details": { "violations": [{"path": "(root)", "message": "'city' is a required property"}] }
  }
}
```

Codes: `unauthorized`, `forbidden`, `bad_request`, `validation_error`,
`tool_not_found`, `tool_already_exists`, `no_capability_match`, `rate_limited`,
`execution_timeout`, `upstream_error`, `execution_error`, `internal_error`.

---

## Configuration

All settings are read from `MCP_GATEWAY_*` environment variables (or a `.env`
file — see [`.env.example`](.env.example)).

| Variable | Default | Description |
|----------|---------|-------------|
| `MCP_GATEWAY_HOST` | `127.0.0.1` | Bind address |
| `MCP_GATEWAY_PORT` | `8080` | Bind port |
| `MCP_GATEWAY_ADMIN_KEYS` | `dev-admin-key` | Comma-separated admin API keys |
| `MCP_GATEWAY_CALLER_KEYS` | `dev-caller-key` | Comma-separated caller API keys |
| `MCP_GATEWAY_GLOBAL_REQUESTS_PER_MINUTE` | `240` | Per-caller request budget |
| `MCP_GATEWAY_DEFAULT_TOOL_RATE_LIMIT_PER_MINUTE` | `60` | Default per-tool limit |
| `MCP_GATEWAY_DEFAULT_TOOL_TIMEOUT_SECONDS` | `30` | Default tool timeout |
| `MCP_GATEWAY_MAX_TOOL_TIMEOUT_SECONDS` | `60` | Hard cap on a tool's timeout |

---

## Development

```bash
pip install -e ".[dev]"
pytest                 # run the test suite
```

The test suite drives the gateway through a real `TestClient`; downstream
tools are simulated with an `httpx.MockTransport`, so no network is touched.

### Project layout

```
mcp-gateway/
├── mcp_gateway/        # the gateway package
├── examples/           # demo tool server + registration script
├── tests/              # pytest suite
├── pyproject.toml
└── README.md
```

---

## Roadmap

The registry and secret store are in-memory and share one interface, so these
are natural next steps without touching the rest of the code:

- Pluggable persistence (Redis / Postgres) for the registry and secrets.
- Per-tool circuit breakers and retries in the executor.
- Streaming / SSE tool responses.
- Embedding-based capability resolution alongside the token-overlap scorer.
- Audit logging of every invocation.

---

## License

MIT — see [LICENSE](LICENSE).
