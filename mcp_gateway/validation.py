"""Request validation: invocation arguments are checked against a tool's
JSON Schema before the tool is ever called."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .errors import BadRequestError, ValidationError
from .models import ToolSpec

_MAX_REPORTED_VIOLATIONS = 20


def validate_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> None:
    """Validate ``arguments`` against ``spec.input_schema``.

    Raises :class:`ValidationError` with a structured list of violations, or
    :class:`BadRequestError` if the tool's own schema is malformed.
    """
    schema = spec.input_schema or {"type": "object"}
    try:
        validator = Draft202012Validator(schema)
    except SchemaError as exc:
        raise BadRequestError(
            f"tool '{spec.name}' has an invalid input schema",
            details={"schema_error": exc.message},
        ) from None

    errors = sorted(validator.iter_errors(arguments), key=lambda e: list(e.path))
    if errors:
        raise ValidationError(
            f"arguments do not match the input schema for tool '{spec.name}'",
            details={
                "violations": [
                    {
                        "path": "/".join(str(p) for p in err.path) or "(root)",
                        "message": err.message,
                    }
                    for err in errors[:_MAX_REPORTED_VIOLATIONS]
                ]
            },
        )
