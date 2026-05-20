"""SQLite-backed persistence for the registry, upstreams, and secrets.

Each registry keeps an in-memory copy for fast reads and write-through to this
store on every mutation, so state survives a gateway restart.

Note: the database file holds delegated credentials in plain text. Protect it
with filesystem permissions, or use ``MCP_GATEWAY_DB_PATH=:memory:`` to opt out
of persistence entirely.
"""

from __future__ import annotations

import sqlite3
import threading

from .models import McpUpstream, ToolSpec

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tools     (name TEXT PRIMARY KEY, data  TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS upstreams (id   TEXT PRIMARY KEY, data  TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secrets   (key  TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class SqliteStore:
    """A small persistence layer. Models are stored as JSON in a TEXT column."""

    def __init__(self, path: str) -> None:
        # check_same_thread=False: the connection is shared across the request
        # threads of the ASGI server; every access is guarded by self._lock.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def _write(self, sql: str, params: tuple) -> None:
        with self._lock:
            self._conn.execute(sql, params)
            self._conn.commit()

    def _read(self, sql: str) -> list[tuple]:
        with self._lock:
            return self._conn.execute(sql).fetchall()

    # --- tools -------------------------------------------------------------

    def save_tool(self, spec: ToolSpec) -> None:
        self._write(
            "INSERT INTO tools(name, data) VALUES(?, ?) "
            "ON CONFLICT(name) DO UPDATE SET data = excluded.data",
            (spec.name, spec.model_dump_json()),
        )

    def delete_tool(self, name: str) -> None:
        self._write("DELETE FROM tools WHERE name = ?", (name,))

    def load_tools(self) -> list[ToolSpec]:
        return [ToolSpec.model_validate_json(row[0]) for row in self._read("SELECT data FROM tools")]

    # --- upstreams ---------------------------------------------------------

    def save_upstream(self, upstream: McpUpstream) -> None:
        self._write(
            "INSERT INTO upstreams(id, data) VALUES(?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
            (upstream.id, upstream.model_dump_json()),
        )

    def delete_upstream(self, upstream_id: str) -> None:
        self._write("DELETE FROM upstreams WHERE id = ?", (upstream_id,))

    def load_upstreams(self) -> list[McpUpstream]:
        return [
            McpUpstream.model_validate_json(row[0])
            for row in self._read("SELECT data FROM upstreams")
        ]

    # --- secrets -----------------------------------------------------------

    def save_secret(self, key: str, value: str) -> None:
        self._write(
            "INSERT INTO secrets(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def delete_secret(self, key: str) -> None:
        self._write("DELETE FROM secrets WHERE key = ?", (key,))

    def load_secrets(self) -> dict[str, str]:
        return {row[0]: row[1] for row in self._read("SELECT key, value FROM secrets")}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
