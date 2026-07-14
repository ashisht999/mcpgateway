"""Tests for embedding-based (semantic) tool resolution."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from mcp_gateway.models import HttpBinding, ToolSpec
from mcp_gateway.registry import ToolRegistry
from mcp_gateway.router import CapabilityQuery, CapabilityRouter
from mcp_gateway.semantic import OpenAIEmbedder, SemanticIndex
from mcp_gateway.store import SqliteStore


def _spec(name: str, description: str, capabilities: list[str]) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        description=description,
        capabilities=capabilities,
        input_schema={"type": "object"},
        output_schema=None,
        auth_mode="none",
        http=HttpBinding(url="https://example.com/" + name),
        rate_limit_per_minute=None,
    )


def test_similarity_ranks_nearest_vector():
    index = SemanticIndex("test-model")
    alpha = _spec("alpha", "apples", ["fruit"])
    beta = _spec("beta", "oranges", ["fruit"])
    index.put(alpha, [1.0, 0.0, 0.0])
    index.put(beta, [0.0, 1.0, 0.0])

    # A query pointing at beta's axis is similar to beta, orthogonal to alpha.
    assert index.similarity([0.0, 1.0, 0.0], "beta") == 1.0
    assert index.similarity([0.0, 1.0, 0.0], "alpha") == 0.0
    assert index.similarity([0.0, 1.0, 0.0], "missing") is None


def test_needs_embedding_tracks_content_changes():
    index = SemanticIndex("test-model")
    spec = _spec("alpha", "apples", ["fruit"])
    assert index.needs_embedding(spec) is True
    index.put(spec, [1.0, 0.0, 0.0])
    assert index.needs_embedding(spec) is False
    # Changing the description invalidates the stored vector.
    changed = _spec("alpha", "apples and pears", ["fruit"])
    assert index.needs_embedding(changed) is True


def test_router_uses_semantic_over_tokens():
    registry = ToolRegistry()
    registry.register(_spec("alpha", "apples", ["fruit"]))
    registry.register(_spec("beta", "oranges", ["fruit"]))
    index = SemanticIndex("test-model")
    index.put(registry.get("alpha"), [1.0, 0.0, 0.0])
    index.put(registry.get("beta"), [0.0, 1.0, 0.0])
    router = CapabilityRouter(registry, index)

    # Query text shares no tokens with either tool; only the embedding (aligned
    # with beta) can distinguish them.
    matches = router.resolve(
        CapabilityQuery(description="citrus"), query_embedding=[0.0, 1.0, 0.0]
    )
    assert matches[0].tool.name == "beta"
    assert "semantic match" in matches[0].reason


def test_router_falls_back_to_tokens_without_embedding():
    registry = ToolRegistry()
    registry.register(_spec("weather", "weather forecast", ["weather"]))
    router = CapabilityRouter(registry, SemanticIndex("test-model"))

    # No query_embedding provided -> token overlap path.
    matches = router.resolve(CapabilityQuery(description="weather forecast"))
    assert matches[0].tool.name == "weather"
    assert "description overlap" in matches[0].reason


def test_index_persists_to_store_and_reloads():
    store = SqliteStore(":memory:")
    index = SemanticIndex("test-model", store=store)
    index.put(_spec("alpha", "apples", ["fruit"]), [0.6, 0.8, 0.0])

    # A fresh index over the same store restores the vector (unit-normalised).
    reloaded = SemanticIndex("test-model", store=store)
    assert reloaded.similarity([0.6, 0.8, 0.0], "alpha") == pytest.approx(1.0)
    # A different model id ignores the stored vector.
    other = SemanticIndex("other-model", store=store)
    assert other.similarity([0.6, 0.8, 0.0], "alpha") is None


def test_embedder_parses_and_orders_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-test"
        return httpx.Response(
            200,
            json={"data": [
                {"index": 1, "embedding": [0.0, 1.0]},
                {"index": 0, "embedding": [1.0, 0.0]},
            ]},
        )

    async def run() -> list[list[float]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            embedder = OpenAIEmbedder(
                client,
                api_key="sk-test",
                model="text-embedding-3-small",
                base_url="https://api.openai.com/v1",
                timeout_seconds=5.0,
            )
            return await embedder.embed(["first", "second"])

    vectors = asyncio.run(run())
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]  # reordered by index
