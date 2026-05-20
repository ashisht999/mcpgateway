"""In-memory registries and credential store, with optional write-through
persistence to a :class:`~mcp_gateway.store.SqliteStore`.

Each registry keeps a dict for fast reads. When a store is attached, it is
loaded once at construction and every mutation is mirrored to it.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from .errors import (
    ToolAlreadyExistsError,
    ToolNotFoundError,
    UpstreamAlreadyExistsError,
    UpstreamNotFoundError,
)
from .models import McpUpstream, ToolSpec

if TYPE_CHECKING:
    from .store import SqliteStore


class ToolRegistry:
    """Holds the set of registered tools, keyed by name."""

    def __init__(self, store: "SqliteStore | None" = None) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._store = store
        self._lock = threading.RLock()
        if store is not None:
            for spec in store.load_tools():
                self._tools[spec.name] = spec

    def register(self, spec: ToolSpec, *, replace: bool = False) -> ToolSpec:
        with self._lock:
            if spec.name in self._tools and not replace:
                raise ToolAlreadyExistsError(
                    f"tool '{spec.name}' is already registered",
                    details={"tool": spec.name},
                )
            self._tools[spec.name] = spec
            if self._store is not None:
                self._store.save_tool(spec)
            return spec

    def get(self, name: str) -> ToolSpec:
        with self._lock:
            try:
                return self._tools[name]
            except KeyError:
                raise ToolNotFoundError(
                    f"tool '{name}' is not registered", details={"tool": name}
                ) from None

    def exists(self, name: str) -> bool:
        with self._lock:
            return name in self._tools

    def unregister(self, name: str) -> None:
        with self._lock:
            if name not in self._tools:
                raise ToolNotFoundError(
                    f"tool '{name}' is not registered", details={"tool": name}
                )
            del self._tools[name]
            if self._store is not None:
                self._store.delete_tool(name)

    def list(self) -> list[ToolSpec]:
        with self._lock:
            return sorted(self._tools.values(), key=lambda t: t.name)

    def count(self) -> int:
        with self._lock:
            return len(self._tools)


class UpstreamRegistry:
    """Holds registered MCP upstream servers, keyed by id."""

    def __init__(self, store: "SqliteStore | None" = None) -> None:
        self._upstreams: dict[str, McpUpstream] = {}
        self._store = store
        self._lock = threading.RLock()
        if store is not None:
            for upstream in store.load_upstreams():
                self._upstreams[upstream.id] = upstream

    def register(self, upstream: McpUpstream, *, replace: bool = False) -> McpUpstream:
        with self._lock:
            if upstream.id in self._upstreams and not replace:
                raise UpstreamAlreadyExistsError(
                    f"upstream '{upstream.id}' is already registered",
                    details={"upstream": upstream.id},
                )
            self._upstreams[upstream.id] = upstream
            if self._store is not None:
                self._store.save_upstream(upstream)
            return upstream

    def get(self, upstream_id: str) -> McpUpstream:
        with self._lock:
            try:
                return self._upstreams[upstream_id]
            except KeyError:
                raise UpstreamNotFoundError(
                    f"upstream '{upstream_id}' is not registered",
                    details={"upstream": upstream_id},
                ) from None

    def exists(self, upstream_id: str) -> bool:
        with self._lock:
            return upstream_id in self._upstreams

    def unregister(self, upstream_id: str) -> None:
        with self._lock:
            if upstream_id not in self._upstreams:
                raise UpstreamNotFoundError(
                    f"upstream '{upstream_id}' is not registered",
                    details={"upstream": upstream_id},
                )
            del self._upstreams[upstream_id]
            if self._store is not None:
                self._store.delete_upstream(upstream_id)

    def list(self) -> list[McpUpstream]:
        with self._lock:
            return sorted(self._upstreams.values(), key=lambda u: u.id)

    def count(self) -> int:
        with self._lock:
            return len(self._upstreams)


class SecretStore:
    """Holds delegated credentials for tools and upstreams.

    Keys are tool names, or ``"upstream:<id>"`` for upstream credentials.
    """

    def __init__(self, store: "SqliteStore | None" = None) -> None:
        self._secrets: dict[str, str] = {}
        self._store = store
        self._lock = threading.RLock()
        if store is not None:
            self._secrets.update(store.load_secrets())

    def put(self, key: str, credential: str) -> None:
        with self._lock:
            self._secrets[key] = credential
            if self._store is not None:
                self._store.save_secret(key, credential)

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._secrets.get(key)

    def delete(self, key: str) -> None:
        with self._lock:
            self._secrets.pop(key, None)
            if self._store is not None:
                self._store.delete_secret(key)
