"""Semantic tool resolution: embeddings + an in-memory vector index.

Two collaborators:

  * :class:`OpenAIEmbedder` — the *async* side. Turns text into a vector by
    calling OpenAI's ``/embeddings`` endpoint over the shared httpx client.
  * :class:`SemanticIndex` — the *sync* side. Holds one vector per tool in
    memory (write-through to SQLite) and scores a query vector against them
    with cosine similarity, so the router can rank tools without any network.

When no API key is configured the whole feature is inert and the router falls
back to token-overlap scoring.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from typing import TYPE_CHECKING

import httpx

from .models import ToolSpec

if TYPE_CHECKING:
    from .store import SqliteStore

logger = logging.getLogger("mcp_gateway")


def tool_text(spec: ToolSpec) -> str:
    """The text an embedding represents for a tool."""
    parts = [spec.name, spec.description, " ".join(spec.capabilities)]
    if spec.input_schema:
        parts.append(json.dumps(spec.input_schema, sort_keys=True))
    return "\n".join(p for p in parts if p)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class OpenAIEmbedder:
    """Computes embeddings via the OpenAI REST API (no SDK dependency)."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: float,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._model = model
        self._url = base_url.rstrip("/") + "/embeddings"
        self._timeout = timeout_seconds

    @property
    def model(self) -> str:
        return self._model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts, preserving order. Raises on API failure."""
        if not texts:
            return []
        response = await self._client.post(
            self._url,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={"model": self._model, "input": texts},
            timeout=self._timeout,
        )
        response.raise_for_status()
        data = response.json()["data"]
        # The API echoes an index per item; sort defensively before extracting.
        ordered = sorted(data, key=lambda item: item["index"])
        return [item["embedding"] for item in ordered]

    async def embed_one(self, text: str) -> list[float]:
        return (await self.embed([text]))[0]


class SemanticIndex:
    """In-memory store of tool vectors with cosine-similarity search."""

    def __init__(self, model: str, store: "SqliteStore | None" = None) -> None:
        self._model = model
        self._store = store
        # name -> (digest, unit-normalised vector)
        self._vectors: dict[str, tuple[str, list[float]]] = {}
        if store is not None:
            for name, (model_id, digest, vector) in store.load_embeddings().items():
                # Drop vectors produced by a different model — dimensions and
                # geometry are not comparable across models.
                if model_id == model:
                    self._vectors[name] = (digest, _normalise(vector))

    def needs_embedding(self, spec: ToolSpec) -> bool:
        """True if this tool has no current vector for its present content."""
        current = self._vectors.get(spec.name)
        return current is None or current[0] != _digest(tool_text(spec))

    def put(self, spec: ToolSpec, vector: list[float]) -> None:
        digest = _digest(tool_text(spec))
        self._vectors[spec.name] = (digest, _normalise(vector))
        if self._store is not None:
            self._store.save_embedding(spec.name, self._model, digest, vector)

    def remove(self, name: str) -> None:
        self._vectors.pop(name, None)
        if self._store is not None:
            self._store.delete_embedding(name)

    def similarity(self, query_unit: list[float], name: str) -> float | None:
        """Cosine similarity in ``0..1`` between a query and a tool, or None.

        ``query_unit`` must already be unit-normalised. Returns None when the
        tool has no vector, so the caller can fall back to token overlap.
        """
        entry = self._vectors.get(name)
        if entry is None:
            return None
        dot = sum(a * b for a, b in zip(query_unit, entry[1]))
        return max(0.0, min(1.0, dot))


def _normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


class SemanticService:
    """Coordinates embedding of tools and queries.

    The tool index is exposed to the router for synchronous scoring; embedding
    itself is asynchronous (a network call) and, for registrations, runs in the
    background so it never blocks or fails an API response.
    """

    def __init__(self, embedder: OpenAIEmbedder, index: SemanticIndex) -> None:
        self._embedder = embedder
        self._index = index
        self._pending_tasks: set[asyncio.Task] = set()

    @property
    def index(self) -> SemanticIndex:
        return self._index

    async def embed_query(self, text: str) -> list[float] | None:
        """Return a unit query vector, or None if embedding fails."""
        if not text.strip():
            return None
        try:
            return _normalise(await self._embedder.embed_one(text))
        except (httpx.HTTPError, KeyError, IndexError) as exc:
            logger.warning("query embedding failed, falling back to tokens: %s", exc)
            return None

    async def index_tools(self, specs: list[ToolSpec]) -> None:
        """Embed and store every tool whose content has no current vector."""
        pending = [s for s in specs if self._index.needs_embedding(s)]
        if not pending:
            return
        try:
            vectors = await self._embedder.embed([tool_text(s) for s in pending])
        except (httpx.HTTPError, KeyError, IndexError) as exc:
            logger.warning("tool embedding failed for %d tool(s): %s", len(pending), exc)
            return
        for spec, vector in zip(pending, vectors):
            self._index.put(spec, vector)
        logger.info("embedded %d tool(s) for semantic resolution", len(pending))

    def schedule_index(self, specs: list[ToolSpec]) -> None:
        """Fire-and-forget background embedding of the given tools."""
        if not specs:
            return
        task = asyncio.create_task(self.index_tools(specs))
        # Keep a reference so the task is not garbage-collected mid-flight.
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    def remove(self, name: str) -> None:
        self._index.remove(name)
