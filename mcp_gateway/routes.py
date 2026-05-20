"""HTTP API surface of the gateway.

Endpoints
---------
  GET  /health                    liveness + tool count (public)
  POST /tools                     register a new tool            (admin)
  PUT  /tools/{name}              create or replace a tool       (admin)
  GET  /tools                     list registered tools          (caller)
  GET  /tools/{name}              fetch one tool spec            (caller)
  DELETE /tools/{name}            unregister a tool              (admin)
  POST /tools/resolve             dynamic capability resolution  (caller)
  POST /tools/{name}/invoke       invoke a tool by name          (caller)
  POST /invoke                    resolve by capability + invoke (caller)
  POST /mcp                       JSON-RPC 2.0 MCP endpoint       (caller)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from starlette.responses import Response

from .auth import Principal
from .errors import BadRequestError, ForbiddenError, NoCapabilityMatchError
from .mcp import handle_mcp_request
from .models import AuthMode, ToolRegistration, ToolSpec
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


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _build_spec(registration: ToolRegistration, components: Any) -> ToolSpec:
    """Validate a registration against runtime limits and build a ToolSpec."""
    max_timeout = components.settings.max_tool_timeout_seconds
    if registration.http.timeout_seconds > max_timeout:
        raise BadRequestError(
            f"http.timeout_seconds exceeds the maximum of {max_timeout}s"
        )
    if registration.auth_mode is AuthMode.DELEGATED and not registration.delegated_credential:
        raise BadRequestError(
            "auth_mode 'delegated' requires a 'delegated_credential'"
        )
    return ToolSpec(
        name=registration.name,
        version=registration.version,
        description=registration.description,
        capabilities=registration.capabilities,
        input_schema=registration.input_schema,
        output_schema=registration.output_schema,
        auth_mode=registration.auth_mode,
        http=registration.http,
        rate_limit_per_minute=registration.rate_limit_per_minute,
    )


def _store_credential(registration: ToolRegistration, components: Any) -> None:
    if registration.auth_mode is AuthMode.DELEGATED and registration.delegated_credential:
        components.secrets.put(registration.name, registration.delegated_credential)
    else:
        components.secrets.delete(registration.name)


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
        return {"status": "ok", "tools_registered": _components(request).registry.count()}

    @router.post("/tools", response_model=ToolSpec, status_code=201, tags=["registry"])
    async def register_tool(
        registration: ToolRegistration,
        request: Request,
        _: Principal = Depends(require_admin),
    ) -> ToolSpec:
        components = _components(request)
        spec = _build_spec(registration, components)
        components.registry.register(spec, replace=False)
        _store_credential(registration, components)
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
        _store_credential(registration, components)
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
        return Response(status_code=204)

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
        return ResolveResponse(matches=components.router.resolve(query))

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
        matches = components.router.resolve(body.query)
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
