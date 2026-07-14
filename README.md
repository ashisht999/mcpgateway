# MCP Gateway

An open-source, **MCP-compatible tool orchestration server** for LLM agents.

The gateway sits between agents and the tools they use. It manages tool
**registration**, **discovery**, and **secure execution** — handling auth
delegation, request validation, rate limiting, and structured error
propagation along the way.

Its defining features:

- **Dynamic routing** — instead of hardcoding tool names, an agent *describes
  what it needs* and the gateway matches that against every registered tool.
- **MCP server auto-discovery** — register an MCP server once and the gateway
  imports *all* of its tools automatically; no per-tool wiring.
- **Persistence** — registered tools and upstreams survive a restart (SQLite).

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
   LLM agent ───▶│                 MCP Gateway                   │──▶ HTTP tool
  (REST / MCP)   │                                               │
                 │   Auth ─▶ Rate limit ─▶ Validation ─▶ Executor │──▶ MCP server A ┐
                 │                  │                            │──▶ MCP server B ┤ tools
                 │      Registry ◀───┴───▶ Capability Router      │──▶ MCP server C ┘ imported
                 │          ▲                                    │
                 │      SQLite store (tools · upstreams · secrets)│
                 └──────────────────────────────────────────────┘
```

A registered tool is either a **direct HTTP endpoint** or **auto-imported from
an MCP server**. Register one MCP server and every tool it advertises appears
in the registry, namespaced as `<upstream-id>.<tool-name>` — so onboarding 100
MCP servers is 100 registrations, not thousands.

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
| [`models.py`](mcp_gateway/models.py)       | Tool, binding & upstream schemas |
| [`errors.py`](mcp_gateway/errors.py)       | Structured error types & codes |
| [`store.py`](mcp_gateway/store.py)         | SQLite persistence layer |
| [`registry.py`](mcp_gateway/registry.py)   | Tool, upstream & credential stores (with write-through) |
| [`router.py`](mcp_gateway/router.py)       | Dynamic capability-based resolution |
| [`semantic.py`](mcp_gateway/semantic.py)   | Embeddings + vector index for semantic resolution |
| [`auth.py`](mcp_gateway/auth.py)           | Bearer-token authentication |
| [`validation.py`](mcp_gateway/validation.py) | JSON Schema argument validation |
| [`rate_limit.py`](mcp_gateway/rate_limit.py) | Token-bucket rate limiting |
| [`mcp_client.py`](mcp_gateway/mcp_client.py) | Outbound MCP client (talks to upstreams) |
| [`upstreams.py`](mcp_gateway/upstreams.py) | MCP upstream sync / tool auto-discovery |
| [`executor.py`](mcp_gateway/executor.py)   | Secure tool execution (HTTP + MCP) + auth delegation |
| [`mcp.py`](mcp_gateway/mcp.py)             | Inbound JSON-RPC 2.0 MCP server endpoint |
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

# 3. In another terminal, run the demo HTTP tool server
uvicorn examples.demo_tool_server:app --port 9001

# 4. Register the demo HTTP tools and exercise them
python examples/register_tools.py
```

To try **MCP server auto-discovery**, also run the demo MCP server and register
it as an upstream (see [Connecting MCP servers](#connecting-mcp-servers)):

```bash
uvicorn examples.demo_mcp_server:app --port 9002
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
| `GET  /health`            | public | Liveness + registered tool/upstream counts |
| `POST /tools`             | admin  | Register an HTTP tool (409 if it exists) |
| `PUT  /tools/{name}`      | admin  | Create or replace an HTTP tool |
| `GET  /tools`             | caller | List registered tools (HTTP + MCP-imported) |
| `GET  /tools/{name}`      | caller | Fetch one tool spec |
| `DELETE /tools/{name}`    | admin  | Unregister a tool |
| `POST /upstreams`         | admin  | Register an MCP server + auto-import its tools |
| `PUT  /upstreams/{id}`    | admin  | Create or replace an MCP upstream |
| `GET  /upstreams`         | caller | List registered MCP upstreams |
| `GET  /upstreams/{id}`    | caller | Fetch one upstream |
| `POST /upstreams/{id}/refresh` | admin | Re-sync an upstream's tools |
| `DELETE /upstreams/{id}`  | admin  | Remove an upstream + its imported tools |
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
`preferred_capabilities` (soft tag overlap), and a free-text `description`.
Scores combine all three into a `0..1` value.

The `description` signal is scored one of two ways:

- **Token overlap (default)** — Jaccard overlap against the tool's text. Cheap,
  offline, and exact-word only.
- **Semantic (opt-in)** — set `MCP_GATEWAY_OPENAI_API_KEY` and the gateway
  embeds each tool once (stored in SQLite) and the query per request, ranking by
  cosine similarity. This matches on *meaning* (e.g. "temperature" ↔ "weather")
  rather than shared words. Tools are embedded in the background on registration
  and re-embedded only when their content changes; if a query embedding fails,
  the router falls back to token overlap. No extra dependency — it calls the
  OpenAI REST API over the existing HTTP client.

#### Enabling semantic resolution

There is nothing to call differently — you set one environment variable and the
same `/tools/resolve`, `/invoke`, and `/mcp` endpoints start ranking by meaning.

```bash
# 1. Provide a key (before starting the gateway)
export MCP_GATEWAY_OPENAI_API_KEY=sk-...
# optional overrides:
export MCP_GATEWAY_EMBEDDING_MODEL=text-embedding-3-small

# 2. Start the gateway — the startup log confirms the active mode:
#    "MCP Gateway ready: ... resolution: semantic (text-embedding-3-small)"
python -m mcp_gateway

# 3. Register tools / upstreams as usual — each is embedded in the background.

# 4. Resolve by meaning, even when the words differ from the tool's text:
curl -X POST http://127.0.0.1:8080/tools/resolve \
  -H "Authorization: Bearer dev-caller-key" \
  -H "Content-Type: application/json" \
  -d '{"description": "how hot is it outside"}'
#    -> matches the "weather" tool; reason: "semantic match (0.71)"
```

Notes for developers:

- **No key set** → the log reads `resolution: token-overlap` and behaviour is
  unchanged. The feature is entirely opt-in.
- The `reason` field tells you which path scored a match: `semantic match (0.71)`
  vs `description overlap [...]` — handy when debugging rankings.
- Embeddings persist in the SQLite DB (`embeddings` table). On restart, tools
  are re-embedded only if their content changed or the model changed.
- Switching `MCP_GATEWAY_EMBEDDING_MODEL` invalidates old vectors automatically
  (they are re-embedded on next use); mixing models is never compared.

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

## Connecting MCP servers

This is how you onboard a fleet of MCP servers. You register the **server**,
not its tools — the gateway connects, runs the MCP handshake, calls
`tools/list`, and imports every tool it finds.

```bash
curl -X POST http://127.0.0.1:8080/upstreams \
  -H "Authorization: Bearer dev-admin-key" \
  -H "Content-Type: application/json" \
  -d '{
    "id": "demo",
    "url": "http://127.0.0.1:9002/mcp",
    "capability_tags": ["text"]
  }'
```

The response reports how many tools were imported:

```jsonc
{ "id": "demo", "tool_count": 2, "last_synced_at": "...", "last_sync_error": null }
```

Imported tools appear in the registry namespaced as `demo.uppercase`,
`demo.word_count`, … and are immediately discoverable and invocable like any
other tool. Invoking one routes a JSON-RPC `tools/call` back to that upstream.

| Field | Required | Purpose |
|---|---|---|
| `id` | yes | Short id; also the tool namespace prefix |
| `url` | yes | The MCP server's HTTP (JSON-RPC) endpoint |
| `auth_mode` | no | `none` or `delegated` |
| `credential` | if `delegated` | Token the gateway sends to the MCP server |
| `capability_tags` | no | Tags added to every tool imported from this server |
| `timeout_seconds` | no | Per-request timeout for this upstream |

Other operations:

- **Registering many** — loop `POST /upstreams` over your server list. If one
  server is unreachable it is still registered, with the failure recorded in
  `last_sync_error`; the rest are unaffected.
- **Re-syncing** — `POST /upstreams/{id}/refresh` re-runs discovery and
  reconciles added/removed tools.
- **Removing** — `DELETE /upstreams/{id}` also unregisters its imported tools.

Because the gateway also *exposes* an MCP endpoint (`POST /mcp`), it acts as a
single aggregated MCP server in front of your whole fleet.

---

## Persistence

Tools, upstreams, and credentials are held in memory for fast reads and
**written through to a SQLite database**, so they survive a restart. The file
is set by `MCP_GATEWAY_DB_PATH` (default `mcp_gateway.db`).

> The database stores delegated credentials in plain text — protect it with
> filesystem permissions. Set `MCP_GATEWAY_DB_PATH=:memory:` for an ephemeral,
> non-persistent store.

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
`tool_not_found`, `tool_already_exists`, `upstream_not_found`,
`upstream_already_exists`, `no_capability_match`, `rate_limited`,
`execution_timeout`, `upstream_error`, `execution_error`, `internal_error`.

---

## Configuration

All settings are read from `MCP_GATEWAY_*` environment variables (or a `.env`
file — see [`.env.example`](.env.example)).

| Variable | Default | Description |
|----------|---------|-------------|
| `MCP_GATEWAY_HOST` | `127.0.0.1` | Bind address |
| `MCP_GATEWAY_PORT` | `8080` | Bind port |
| `MCP_GATEWAY_DB_PATH` | `mcp_gateway.db` | SQLite file (`:memory:` to disable persistence) |
| `MCP_GATEWAY_ADMIN_KEYS` | `dev-admin-key` | Comma-separated admin API keys |
| `MCP_GATEWAY_CALLER_KEYS` | `dev-caller-key` | Comma-separated caller API keys |
| `MCP_GATEWAY_GLOBAL_REQUESTS_PER_MINUTE` | `240` | Per-caller request budget |
| `MCP_GATEWAY_DEFAULT_TOOL_RATE_LIMIT_PER_MINUTE` | `60` | Default per-tool limit |
| `MCP_GATEWAY_DEFAULT_TOOL_TIMEOUT_SECONDS` | `30` | Default tool timeout |
| `MCP_GATEWAY_MAX_TOOL_TIMEOUT_SECONDS` | `60` | Hard cap on a tool's timeout |
| `MCP_GATEWAY_OPENAI_API_KEY` | *(unset)* | Enables semantic resolution when set |
| `MCP_GATEWAY_EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model |
| `MCP_GATEWAY_EMBEDDING_BASE_URL` | `https://api.openai.com/v1` | Embeddings API base URL |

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
├── examples/           # demo HTTP tool server, demo MCP server, scripts
├── tests/              # pytest suite
├── pyproject.toml
└── README.md
```

---

## Roadmap

- Background/periodic re-sync of MCP upstreams instead of manual refresh.
- stdio-transport MCP upstreams (local subprocess MCP servers).
- Pluggable persistence backends (Redis / Postgres) behind the store interface.
- Per-tool circuit breakers and retries in the executor.
- Local (offline) embedding backend alongside the OpenAI one.
- Audit logging of every invocation.

---

## License

MIT — see [LICENSE](LICENSE).
