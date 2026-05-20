"""In-memory tool registry and credential store.

Both stores are deliberately simple and thread-safe. They expose the same
interface a persistent backend would, so swapping in Redis/Postgres later only
touches these two classes.
"""

from __future__ import annotations

import threading

from .errors import ToolAlreadyExistsError, ToolNotFoundError
from .models import ToolSpec


class ToolRegistry:
    """Holds the set of registered tools, keyed by name."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._lock = threading.RLock()

    def register(self, spec: ToolSpec, *, replace: bool = False) -> ToolSpec:
        with self._lock:
            if spec.name in self._tools and not replace:
                raise ToolAlreadyExistsError(
                    f"tool '{spec.name}' is already registered",
                    details={"tool": spec.name},
                )
            self._tools[spec.name] = spec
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

    def list(self) -> list[ToolSpec]:
        with self._lock:
            return sorted(self._tools.values(), key=lambda t: t.name)

    def count(self) -> int:
        with self._lock:
            return len(self._tools)


class SecretStore:
    """Holds delegated tool credentials. Its contents are never serialized."""

    def __init__(self) -> None:
        self._secrets: dict[str, str] = {}
        self._lock = threading.RLock()

    def put(self, tool: str, credential: str) -> None:
        with self._lock:
            self._secrets[tool] = credential

    def get(self, tool: str) -> str | None:
        with self._lock:
            return self._secrets.get(tool)

    def delete(self, tool: str) -> None:
        with self._lock:
            self._secrets.pop(tool, None)
