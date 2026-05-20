import pytest

from mcp_gateway.errors import ToolAlreadyExistsError, ToolNotFoundError
from mcp_gateway.models import HttpBinding, ToolSpec
from mcp_gateway.registry import SecretStore, ToolRegistry


def _spec(name: str = "tool") -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        description="a tool",
        capabilities=["x"],
        input_schema={"type": "object"},
        output_schema=None,
        auth_mode="none",
        http=HttpBinding(url="https://example.com/" + name),
        rate_limit_per_minute=None,
    )


def test_register_and_get():
    registry = ToolRegistry()
    registry.register(_spec("a"))
    assert registry.get("a").name == "a"
    assert registry.count() == 1


def test_duplicate_registration_raises():
    registry = ToolRegistry()
    registry.register(_spec("a"))
    with pytest.raises(ToolAlreadyExistsError):
        registry.register(_spec("a"))
    # replace=True overwrites instead of raising.
    registry.register(_spec("a"), replace=True)


def test_missing_tool_raises():
    registry = ToolRegistry()
    with pytest.raises(ToolNotFoundError):
        registry.get("nope")
    with pytest.raises(ToolNotFoundError):
        registry.unregister("nope")


def test_unregister_and_list_is_sorted():
    registry = ToolRegistry()
    registry.register(_spec("b"))
    registry.register(_spec("a"))
    assert [t.name for t in registry.list()] == ["a", "b"]
    registry.unregister("a")
    assert [t.name for t in registry.list()] == ["b"]


def test_secret_store():
    store = SecretStore()
    store.put("a", "secret")
    assert store.get("a") == "secret"
    store.delete("a")
    assert store.get("a") is None
