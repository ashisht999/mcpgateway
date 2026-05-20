import pytest

from mcp_gateway.errors import ValidationError
from mcp_gateway.models import HttpBinding, ToolSpec
from mcp_gateway.validation import validate_arguments


def _spec() -> ToolSpec:
    return ToolSpec(
        name="t",
        version="1.0.0",
        description="a tool",
        capabilities=[],
        input_schema={
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
        output_schema=None,
        auth_mode="none",
        http=HttpBinding(url="https://example.com/t"),
        rate_limit_per_minute=None,
    )


def test_valid_arguments_pass():
    validate_arguments(_spec(), {"city": "Paris"})


def test_missing_required_field_raises():
    with pytest.raises(ValidationError):
        validate_arguments(_spec(), {})


def test_wrong_type_raises():
    with pytest.raises(ValidationError) as exc:
        validate_arguments(_spec(), {"city": 123})
    assert exc.value.details["violations"]
