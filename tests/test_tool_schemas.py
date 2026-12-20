"""Tests for the parameters as an MCP client is told them."""

from typing import Any

import probatio

from custom_components.llm_admin_tools.tools import TOOL_CLASSES
from custom_components.llm_admin_tools.tools.catalog import TOOL_CLASSES_FOR_CHANGES


def _mixed_types(schema: Any, path: str) -> list[str]:
    """Return where a value may be of unrelated types, such as text or an object."""
    found = []
    if isinstance(schema, dict):
        types = {
            option.get("type")
            for option in schema.get("anyOf", ())
            if isinstance(option, dict)
        }
        if {"string", "object"} <= types or {"array", "object"} <= types:
            found.append(path)
        for key, value in schema.items():
            found += _mixed_types(value, f"{path}/{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            found += _mixed_types(value, f"{path}/{index}")
    return found


def test_each_parameter_has_one_kind_of_value() -> None:
    """A length check on an untyped value makes a client think text would do."""
    for tool_class in {*TOOL_CLASSES, *TOOL_CLASSES_FOR_CHANGES}:
        parameters = getattr(tool_class, "parameters", None)
        if not isinstance(parameters, probatio.Schema):
            continue
        schema = probatio.to_openapi(parameters, openapi_version="3.1.0")
        assert _mixed_types(schema, tool_class.name) == []
