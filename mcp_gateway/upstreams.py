"""Auto-discovery: importing an MCP upstream's tools into the registry.

Registering one upstream server can import many tools. Each imported tool is
namespaced as ``<upstream_id>.<remote_tool_name>`` so tools from different
servers never collide.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .errors import GatewayError
from .mcp_client import McpClient
from .models import AuthMode, McpBinding, McpUpstream, ToolSource, ToolSpec, utcnow
from .registry import ToolRegistry, UpstreamRegistry

logger = logging.getLogger("mcp_gateway")

_UNSAFE_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_.-]")


def _import_tool(upstream: McpUpstream, remote: dict[str, Any]) -> ToolSpec:
    """Convert one MCP ``tools/list`` entry into a registry ToolSpec."""
    remote_name = remote["name"]
    safe = _UNSAFE_NAME_CHARS.sub("_", remote_name)
    name = f"{upstream.id}.{safe}"[:64]
    return ToolSpec(
        name=name,
        version="mcp",
        description=remote.get("description")
        or f"{remote_name} (via MCP upstream '{upstream.id}')",
        capabilities=sorted({upstream.id, *upstream.capability_tags}),
        input_schema=remote.get("inputSchema") or {"type": "object"},
        output_schema=None,
        auth_mode=AuthMode.NONE,
        source=ToolSource.MCP,
        http=None,
        mcp=McpBinding(upstream_id=upstream.id, remote_tool_name=remote_name),
        rate_limit_per_minute=None,
    )


class UpstreamSyncService:
    """Synchronizes an upstream's advertised tools into the tool registry."""

    def __init__(
        self,
        mcp_client: McpClient,
        registry: ToolRegistry,
        upstreams: UpstreamRegistry,
    ) -> None:
        self._mcp_client = mcp_client
        self._registry = registry
        self._upstreams = upstreams

    async def sync(self, upstream: McpUpstream) -> McpUpstream:
        """Discover ``upstream``'s tools and reconcile them into the registry.

        Never raises: a failure to reach the upstream is recorded on the
        upstream's ``last_sync_error`` so that registering many servers at once
        does not abort on the first unreachable one.
        """
        try:
            remote_tools = await self._mcp_client.list_tools(upstream)
        except GatewayError as exc:
            logger.warning("upstream '%s' sync failed: %s", upstream.id, exc.message)
            upstream.last_sync_error = exc.message
            upstream.last_synced_at = utcnow()
            return self._upstreams.register(upstream, replace=True)

        imported: set[str] = set()
        for remote in remote_tools:
            if not isinstance(remote, dict) or not remote.get("name"):
                continue
            spec = _import_tool(upstream, remote)
            self._registry.register(spec, replace=True)
            imported.add(spec.name)

        # Drop tools this upstream used to expose but no longer does.
        for existing in self._registry.list():
            if (
                existing.source is ToolSource.MCP
                and existing.mcp is not None
                and existing.mcp.upstream_id == upstream.id
                and existing.name not in imported
            ):
                self._registry.unregister(existing.name)

        upstream.tool_count = len(imported)
        upstream.last_synced_at = utcnow()
        upstream.last_sync_error = None
        return self._upstreams.register(upstream, replace=True)

    def remove_upstream_tools(self, upstream_id: str) -> int:
        """Unregister every tool imported from ``upstream_id``. Returns the count."""
        removed = 0
        for existing in self._registry.list():
            if (
                existing.source is ToolSource.MCP
                and existing.mcp is not None
                and existing.mcp.upstream_id == upstream_id
            ):
                self._registry.unregister(existing.name)
                removed += 1
        return removed
