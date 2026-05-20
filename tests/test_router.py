from mcp_gateway.models import HttpBinding, ToolSpec
from mcp_gateway.registry import ToolRegistry
from mcp_gateway.router import CapabilityQuery, CapabilityRouter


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


def _router() -> CapabilityRouter:
    registry = ToolRegistry()
    registry.register(_spec("weather", "Returns the current weather forecast", ["weather", "geo"]))
    registry.register(_spec("calculator", "Performs arithmetic calculations", ["math"]))
    registry.register(_spec("search", "Searches the public web for documents", ["search", "web"]))
    return CapabilityRouter(registry)


def test_resolve_by_required_capability_filters():
    matches = _router().resolve(CapabilityQuery(required_capabilities=["math"]))
    assert [m.tool.name for m in matches] == ["calculator"]


def test_resolve_by_description():
    matches = _router().resolve(CapabilityQuery(description="I want the weather forecast"))
    assert matches
    assert matches[0].tool.name == "weather"


def test_resolve_with_no_match_returns_empty():
    matches = _router().resolve(CapabilityQuery(required_capabilities=["nonexistent"]))
    assert matches == []


def test_preferred_capabilities_rank_higher():
    matches = _router().resolve(
        CapabilityQuery(description="find documents", preferred_capabilities=["search"])
    )
    assert matches[0].tool.name == "search"


def test_limit_is_respected():
    matches = _router().resolve(
        CapabilityQuery(description="weather math search documents", limit=2)
    )
    assert len(matches) <= 2
