"""Gemini schema-dialect translation.

Gemini rejects standard JSON Schema in several ways that produce hard 400s, so
the rewrite is worth pinning down explicitly.
"""

from __future__ import annotations

from pipeline_sentinel.agents.engines.gemini_engine import _to_gemini_schema
from pipeline_sentinel.agents.schemas import (
    ALERT_STRATEGIST_SCHEMA,
    LOG_ANALYST_SCHEMA,
    PIPELINE_DEBUGGER_SCHEMA,
)


def _walk(node, seen=None):
    """Yield every dict in the schema tree."""
    if seen is None:
        seen = []
    if isinstance(node, dict):
        seen.append(node)
        for value in node.values():
            _walk(value, seen)
    elif isinstance(node, list):
        for item in node:
            _walk(item, seen)
    return seen


def test_types_are_uppercased():
    out = _to_gemini_schema({"type": "object", "properties": {"a": {"type": "string"}}})
    assert out["type"] == "OBJECT"
    assert out["properties"]["a"]["type"] == "STRING"


def test_additional_properties_is_dropped():
    # Gemini rejects this key outright rather than ignoring it.
    out = _to_gemini_schema(
        {"type": "object", "additionalProperties": False, "properties": {}}
    )
    assert "additionalProperties" not in out


def test_nullable_union_collapses_to_nullable_flag():
    out = _to_gemini_schema({"type": ["string", "null"]})
    assert out["type"] == "STRING"
    assert out["nullable"] is True


def test_array_items_are_translated():
    out = _to_gemini_schema(
        {"type": "array", "items": {"type": "object", "properties": {"n": {"type": "integer"}}}}
    )
    assert out["type"] == "ARRAY"
    assert out["items"]["type"] == "OBJECT"
    assert out["items"]["properties"]["n"]["type"] == "INTEGER"


def test_required_and_enum_survive():
    out = _to_gemini_schema(
        {
            "type": "object",
            "properties": {"sev": {"type": "string", "enum": ["low", "high"]}},
            "required": ["sev"],
        }
    )
    assert out["required"] == ["sev"]
    assert out["properties"]["sev"]["enum"] == ["low", "high"]


def test_real_agent_schemas_translate_cleanly():
    for schema in (LOG_ANALYST_SCHEMA, PIPELINE_DEBUGGER_SCHEMA, ALERT_STRATEGIST_SCHEMA):
        out = _to_gemini_schema(schema)
        for node in _walk(out):
            assert "additionalProperties" not in node
            node_type = node.get("type")
            if isinstance(node_type, str):
                assert node_type.isupper(), f"untranslated type: {node_type}"
            assert not isinstance(node_type, list), "unions must collapse to nullable"
