"""HTTP API surface of the gateway.

Endpoints
---------
  GET    /health                    liveness + counts                (public)
  POST   /tools                     register an HTTP tool            (admin)
  PUT    /tools/{name}              create or replace an HTTP tool   (admin)
  GET    /tools                     list registered tools            (caller)
  GET    /tools/{name}              fetch one tool spec              (caller)
  DELETE /tools/{name}              unregister a tool                (admin)
  POST   /upstreams                 register an MCP server + sync    (admin)
  PUT    /upstreams/{id}            create or replace an MCP server  (admin)
  GET    /upstreams                 list MCP upstreams               (caller)
  GET    /upstreams/{id}            fetch one upstream               (caller)
  POST   /upstreams/{id}/refresh    re-sync an upstream's tools      (admin)
  DELETE /upstreams/{id}            remove an upstream + its tools   (admin)
  POST   /tools/resolve             dynamic capability resolution    (caller)
  POST   /tools/{name}/invoke       invoke a tool by name            (caller)
  POST   /invoke                    resolve by capability + invoke   (caller)
  POST   /mcp                       JSON-RPC 2.0 MCP endpoint         (caller)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from starlette.responses import Response

from .auth import Principal
from .errors import BadRequestError, ForbiddenError, NoCapabilityMatchError
from .mcp import handle_mcp_request
from .models import (
    AuthMode,
    McpUpstream,
    McpUpstreamRegistration,
    ToolRegistration,
    ToolSource,
    ToolSpec,
)
from .router import CapabilityQuery, ResolutionMatch
from .validation import validate_arguments


def _components(request: Request) -> Any:
    return request.app.state.components


def require_principal(request: Request) -> Principal:
    """Authenticate any request. Used as a FastAPI dependency."""
    components = request.app.state.components
    return components.authenticator.authenticate(request.headers.get("authorization"))


def require_admin(principal: Principal = Depends(require_principal)) -> Principal:
    """Authenticate and require the admin role."""
    if not principal.is_admin:
        raise ForbiddenError("this operation requires an admin API key")
    return principal


# --------------------------------------------------------------------------
# Request / response models
# --------------------------------------------------------------------------


class InvokeByNameRequest(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    passthrough_credential: str | None = None


class InvokeByCapabilityRequest(BaseModel):
    query: CapabilityQuery
    arguments: dict[str, Any] = Field(default_factory=dict)
    passthrough_credential: str | None = None


class InvocationResult(BaseModel):
    tool: str
    version: str
    success: bool
    output: Any | None = None
    latency_ms: float | None = None
    resolved_via: str | None = None


class ResolveResponse(BaseModel):
    matches: list[ResolutionMatch]


class ToolListResponse(BaseModel):
    count: int
    tools: list[ToolSpec]


class UpstreamListResponse(BaseModel):
    count: int
    upstreams: list[McpUpstream]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _build_spec(registration: ToolRegistration, components: Any) -> ToolSpec:
    """Validate an HTTP-tool registration against runtime limits."""
    max_timeout = components.settings.max_tool_timeout_seconds
    if registration.http.timeout_seconds > max_timeout:
        raise BadRequestError(
            f"http.timeout_seconds exceeds the maximum of {max_timeout}s"
        )
    if registration.auth_mode is AuthMode.DELEGATED and not registration.delegated_credential:
        raise BadRequestError("auth_mode 'delegated' requires a 'delegated_credential'")
    return ToolSpec(
        name=registration.name,
        version=registration.version,
        description=registration.description,
        capabilities=registration.capabilities,
        input_schema=registration.input_schema,
        output_schema=registration.output_schema,
        auth_mode=registration.auth_mode,
        source=ToolSource.HTTP,
        http=registration.http,
        mcp=None,
        rate_limit_per_minute=registration.rate_limit_per_minute,
    )


def _store_tool_credential(registration: ToolRegistration, components: Any) -> None:
    if registration.auth_mode is AuthMode.DELEGATED and registration.delegated_credential:
        components.secrets.put(registration.name, registration.delegated_credential)
    else:
        components.secrets.delete(registration.name)


def _build_upstream(registration: McpUpstreamRegistration) -> McpUpstream:
    if registration.auth_mode is AuthMode.PASSTHROUGH:
        raise BadRequestError(
            "MCP upstreams support auth_mode 'none' or 'delegated' only"
        )
    if registration.auth_mode is AuthMode.DELEGATED and not registration.credential:
        raise BadRequestError("auth_mode 'delegated' requires a 'credential'")
    return McpUpstream(
        id=registration.id,
        url=registration.url,
        description=registration.description,
        auth_mode=registration.auth_mode,
        auth_header=registration.auth_header,
        auth_value_template=registration.auth_value_template,
        capability_tags=registration.capability_tags,
        timeout_seconds=registration.timeout_seconds,
    )


def _store_upstream_credential(
    registration: McpUpstreamRegistration, components: Any
) -> None:
    key = f"upstream:{registration.id}"
    if registration.auth_mode is AuthMode.DELEGATED and registration.credential:
        components.secrets.put(key, registration.credential)
    else:
        components.secrets.delete(key)


async def _resolve(components: Any, query: CapabilityQuery) -> list[ResolutionMatch]:
    """Resolve a capability query, embedding it first when semantic is enabled."""
    query_embedding = None
    if components.semantic is not None and query.description:
        query_embedding = await components.semantic.embed_query(query.description)
    return components.router.resolve(query, query_embedding=query_embedding)


def _enforce_rate_limit(components: Any, principal: Principal, spec: ToolSpec) -> None:
    per_minute = (
        spec.rate_limit_per_minute
        or components.settings.default_tool_rate_limit_per_minute
    )
    components.rate_limiter.check(f"{principal.key_id}:{spec.name}", per_minute)


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/health", tags=["meta"])
    async def health(request: Request) -> dict[str, Any]:
        components = _components(request)
        return {
            "status": "ok",
            "tools_registered": components.registry.count(),
            "upstreams_registered": components.upstreams.count(),
        }

    # --- HTTP tool registry ------------------------------------------------

    @router.post("/tools", response_model=ToolSpec, status_code=201, tags=["registry"])
    async def register_tool(
        registration: ToolRegistration,
        request: Request,
        _: Principal = Depends(require_admin),
    ) -> ToolSpec:
        components = _components(request)
        spec = _build_spec(registration, components)
        components.registry.register(spec, replace=False)
        _store_tool_credential(registration, components)
        if components.semantic is not None:
            components.semantic.schedule_index([spec])
        return spec

    @router.put("/tools/{name}", response_model=ToolSpec, tags=["registry"])
    async def upsert_tool(
        name: str,
        registration: ToolRegistration,
        request: Request,
        _: Principal = Depends(require_admin),
    ) -> ToolSpec:
        if registration.name != name:
            raise BadRequestError("the path name must match the body 'name'")
        components = _components(request)
        spec = _build_spec(registration, components)
        components.registry.register(spec, replace=True)
        _store_tool_credential(registration, components)
        if components.semantic is not None:
            components.semantic.schedule_index([spec])
        return spec

    @router.get("/tools", response_model=ToolListResponse, tags=["registry"])
    async def list_tools(
        request: Request, _: Principal = Depends(require_principal)
    ) -> ToolListResponse:
        tools = _components(request).registry.list()
        return ToolListResponse(count=len(tools), tools=tools)

    @router.get("/tools/{name}", response_model=ToolSpec, tags=["registry"])
    async def get_tool(
        name: str, request: Request, _: Principal = Depends(require_principal)
    ) -> ToolSpec:
        return _components(request).registry.get(name)

    @router.delete("/tools/{name}", status_code=204, tags=["registry"])
    async def delete_tool(
        name: str, request: Request, _: Principal = Depends(require_admin)
    ) -> Response:
        components = _components(request)
        components.registry.unregister(name)
        components.secrets.delete(name)
        if components.semantic is not None:
            components.semantic.remove(name)
        return Response(status_code=204)

    # --- MCP upstreams -----------------------------------------------------

    @router.post(
        "/upstreams", response_model=McpUpstream, status_code=201, tags=["upstreams"]
    )
    async def register_upstream(
        registration: McpUpstreamRegistration,
        request: Request,
        _: Principal = Depends(require_admin),
    ) -> McpUpstream:
        components = _components(request)
        upstream = _build_upstream(registration)
        components.upstreams.register(upstream, replace=False)
        _store_upstream_credential(registration, components)
        # Auto-discover the upstream's tools. sync() records, rather than
        # raises, any failure to reach the server.
        return await components.sync_service.sync(upstream)

    @router.put("/upstreams/{upstream_id}", response_model=McpUpstream, tags=["upstreams"])
    async def upsert_upstream(
        upstream_id: str,
        registration: McpUpstreamRegistration,
        request: Request,
        _: Principal = Depends(require_admin),
    ) -> McpUpstream:
        if registration.id != upstream_id:
            raise BadRequestError("the path id must match the body 'id'")
        components = _components(request)
        upstream = _build_upstream(registration)
        components.upstreams.register(upstream, replace=True)
        _store_upstream_credential(registration, components)
        return await components.sync_service.sync(upstream)

    @router.get("/upstreams", response_model=UpstreamListResponse, tags=["upstreams"])
    async def list_upstreams(
        request: Request, _: Principal = Depends(require_principal)
    ) -> UpstreamListResponse:
        upstreams = _components(request).upstreams.list()
        return UpstreamListResponse(count=len(upstreams), upstreams=upstreams)

    @router.get("/upstreams/{upstream_id}", response_model=McpUpstream, tags=["upstreams"])
    async def get_upstream(
        upstream_id: str, request: Request, _: Principal = Depends(require_principal)
    ) -> McpUpstream:
        return _components(request).upstreams.get(upstream_id)

    @router.post(
        "/upstreams/{upstream_id}/refresh", response_model=McpUpstream, tags=["upstreams"]
    )
    async def refresh_upstream(
        upstream_id: str, request: Request, _: Principal = Depends(require_admin)
    ) -> McpUpstream:
        components = _components(request)
        upstream = components.upstreams.get(upstream_id)
        return await components.sync_service.sync(upstream)

    @router.delete("/upstreams/{upstream_id}", status_code=204, tags=["upstreams"])
    async def delete_upstream(
        upstream_id: str, request: Request, _: Principal = Depends(require_admin)
    ) -> Response:
        components = _components(request)
        components.upstreams.get(upstream_id)  # raises 404 if unknown
        components.sync_service.remove_upstream_tools(upstream_id)
        components.upstreams.unregister(upstream_id)
        components.secrets.delete(f"upstream:{upstream_id}")
        return Response(status_code=204)

    # --- discovery ---------------------------------------------------------

    @router.post("/tools/resolve", response_model=ResolveResponse, tags=["discovery"])
    async def resolve_tools(
        query: CapabilityQuery,
        request: Request,
        principal: Principal = Depends(require_principal),
    ) -> ResolveResponse:
        components = _components(request)
        components.rate_limiter.check(
            f"{principal.key_id}:_resolve", components.settings.global_requests_per_minute
        )
        matches = await _resolve(components, query)
        return ResolveResponse(matches=matches)

    # --- invocation --------------------------------------------------------

    @router.post(
        "/tools/{name}/invoke", response_model=InvocationResult, tags=["invocation"]
    )
    async def invoke_tool(
        name: str,
        body: InvokeByNameRequest,
        request: Request,
        principal: Principal = Depends(require_principal),
    ) -> InvocationResult:
        components = _components(request)
        spec = components.registry.get(name)
        _enforce_rate_limit(components, principal, spec)
        validate_arguments(spec, body.arguments)
        outcome = await components.executor.execute(
            spec, body.arguments, passthrough_credential=body.passthrough_credential
        )
        return InvocationResult(
            tool=spec.name,
            version=spec.version,
            success=True,
            output=outcome.output,
            latency_ms=outcome.latency_ms,
        )

    @router.post("/invoke", response_model=InvocationResult, tags=["invocation"])
    async def invoke_by_capability(
        body: InvokeByCapabilityRequest,
        request: Request,
        principal: Principal = Depends(require_principal),
    ) -> InvocationResult:
        components = _components(request)
        matches = await _resolve(components, body.query)
        if not matches:
            raise NoCapabilityMatchError(
                "no registered tool matches the requested capabilities",
                details={"query": body.query.model_dump()},
            )
        best = matches[0]
        spec = best.tool
        _enforce_rate_limit(components, principal, spec)
        validate_arguments(spec, body.arguments)
        outcome = await components.executor.execute(
            spec, body.arguments, passthrough_credential=body.passthrough_credential
        )
        return InvocationResult(
            tool=spec.name,
            version=spec.version,
            success=True,
            output=outcome.output,
            latency_ms=outcome.latency_ms,
            resolved_via=f"capability-match (score={best.score})",
        )

    # --- MCP server endpoint ----------------------------------------------

    @router.post("/mcp", tags=["mcp"])
    async def mcp_endpoint(
        request: Request, principal: Principal = Depends(require_principal)
    ) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception:
            raise BadRequestError("request body must be valid JSON") from None
        return await handle_mcp_request(payload, _components(request), principal)

    return router
