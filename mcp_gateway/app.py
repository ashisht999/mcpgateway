"""Application wiring: builds the FastAPI app and its component graph."""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import __version__
from .auth import Authenticator
from .config import GatewaySettings
from .errors import BadRequestError, GatewayError
from .executor import ToolExecutor
from .mcp_client import McpClient
from .rate_limit import RateLimiter
from .registry import SecretStore, ToolRegistry, UpstreamRegistry
from .router import CapabilityRouter
from .routes import build_router
from .store import SqliteStore
from .upstreams import UpstreamSyncService

logger = logging.getLogger("mcp_gateway")


@dataclass
class GatewayComponents:
    """The live object graph shared across all requests."""

    settings: GatewaySettings
    store: SqliteStore
    registry: ToolRegistry
    upstreams: UpstreamRegistry
    secrets: SecretStore
    router: CapabilityRouter
    rate_limiter: RateLimiter
    mcp_client: McpClient
    executor: ToolExecutor
    sync_service: UpstreamSyncService
    authenticator: Authenticator


def create_app(
    settings: GatewaySettings | None = None,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Build a configured FastAPI application.

    ``http_client`` lets tests inject a mock transport; in production the
    gateway creates and owns its own client.
    """
    settings = settings or GatewaySettings()

    store = SqliteStore(settings.db_path)
    registry = ToolRegistry(store=store)
    upstreams = UpstreamRegistry(store=store)
    secrets = SecretStore(store=store)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient()
    mcp_client = McpClient(client, secrets)

    components = GatewayComponents(
        settings=settings,
        store=store,
        registry=registry,
        upstreams=upstreams,
        secrets=secrets,
        router=CapabilityRouter(registry),
        rate_limiter=RateLimiter(),
        mcp_client=mcp_client,
        executor=ToolExecutor(client, secrets, mcp_client, upstreams),
        sync_service=UpstreamSyncService(mcp_client, registry, upstreams),
        authenticator=Authenticator(settings),
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.uses_default_dev_keys():
            logger.warning(
                "MCP Gateway is using default development API keys. "
                "Set MCP_GATEWAY_ADMIN_KEYS / MCP_GATEWAY_CALLER_KEYS before "
                "exposing this gateway."
            )
        logger.info(
            "MCP Gateway ready: %d tool(s), %d upstream(s) loaded from %s",
            registry.count(),
            upstreams.count(),
            settings.db_path,
        )
        yield
        store.close()
        if owns_client:
            await client.aclose()

    app = FastAPI(
        title="MCP Gateway",
        description="MCP-compatible tool orchestration server for LLM agents.",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.components = components

    @app.exception_handler(GatewayError)
    async def _handle_gateway_error(_request, exc: GatewayError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation(
        _request, exc: RequestValidationError
    ) -> JSONResponse:
        err = BadRequestError(
            "request payload is malformed",
            details={"errors": jsonable_encoder(exc.errors())},
        )
        return JSONResponse(status_code=err.http_status, content=err.to_dict())

    app.include_router(build_router())
    return app
