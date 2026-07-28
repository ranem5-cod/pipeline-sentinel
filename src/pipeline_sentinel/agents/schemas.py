"""JSON schemas constraining each agent's structured output.

Every schema sets additionalProperties:false and lists all keys in `required`,
which is what the structured-outputs API requires.
"""

from __future__ import annotations

from typing import Any

_EVIDENCE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "source": {
            "type": "string",
            "description": "Which tool call produced this, e.g. 'get_error_signatures'.",
        },
        "detail": {"type": "string", "description": "What the data shows."},
        "sample": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Up to 5 verbatim log lines or values.",
        },
    },
    "required": ["source", "detail", "sample"],
    "additionalProperties": False,
}

_FINDING: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {
            "type": "string",
            "enum": [
                "error_spike",
                "new_error_signature",
                "latency_regression",
                "throughput_drop",
                "schema_drift",
                "data_quality",
                "stage_failure",
                "upstream_dependency",
                "resource_exhaustion",
            ],
        },
        "severity": {"type": "string", "enum": ["info", "low", "medium", "high", "critical"]},
        "title": {"type": "string", "description": "Terse headline, <= 120 chars."},
        "description": {"type": "string"},
        "stage": {"type": ["string", "null"]},
        "evidence": {"type": "array", "items": _EVIDENCE, "minItems": 1},
    },
    "required": ["kind", "severity", "title", "description", "stage", "evidence"],
    "additionalProperties": False,
}

LOG_ANALYST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "narrative": {
            "type": "string",
            "description": "2-4 sentences on what the logs show. Lead with the outcome.",
        },
        "findings": {"type": "array", "items": _FINDING},
    },
    "required": ["narrative", "findings"],
    "additionalProperties": False,
}

_HYPOTHESIS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One sentence naming the suspected cause."},
        "confidence": {"type": "number", "description": "0.0 to 1.0."},
        "reasoning": {"type": "string", "description": "Why the evidence supports this."},
        "supporting_finding_ids": {"type": "array", "items": {"type": "string"}},
        "suggested_checks": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Concrete next checks that would confirm or refute this.",
        },
    },
    "required": [
        "summary",
        "confidence",
        "reasoning",
        "supporting_finding_ids",
        "suggested_checks",
    ],
    "additionalProperties": False,
}

PIPELINE_DEBUGGER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "narrative": {"type": "string", "description": "2-4 sentences. Lead with the outcome."},
        "blast_radius": {
            "type": "string",
            "description": "Which stages and datasets are affected downstream.",
        },
        "failing_stage": {"type": ["string", "null"]},
        "hypotheses": {"type": "array", "items": _HYPOTHESIS},
        "remediation_steps": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ordered, concrete actions an on-call engineer can take.",
        },
        "confidence_note": {
            "type": ["string", "null"],
            "description": "State plainly what the data does NOT establish.",
        },
        "findings": {"type": "array", "items": _FINDING},
    },
    "required": [
        "narrative",
        "blast_radius",
        "failing_stage",
        "hypotheses",
        "remediation_steps",
        "confidence_note",
        "findings",
    ],
    "additionalProperties": False,
}

_ALERT: dict[str, Any] = {
    "type": "object",
    "properties": {
        "dedup_key": {
            "type": "string",
            "description": "Echo the dedup_key of the finding this alert is built from.",
        },
        "severity": {"type": "string", "enum": ["info", "low", "medium", "high", "critical"]},
        "title": {"type": "string", "description": "What a pager should show. <= 120 chars."},
        "summary": {
            "type": "string",
            "description": "What happened, what is affected, what to do first.",
        },
        "stage": {"type": ["string", "null"]},
        "finding_ids": {"type": "array", "items": {"type": "string"}},
        "remediation_steps": {"type": "array", "items": {"type": "string"}},
        "runbook_url": {"type": ["string", "null"]},
    },
    "required": [
        "dedup_key",
        "severity",
        "title",
        "summary",
        "stage",
        "finding_ids",
        "remediation_steps",
        "runbook_url",
    ],
    "additionalProperties": False,
}

ALERT_STRATEGIST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "narrative": {"type": "string", "description": "1-2 sentences on the alerting decision."},
        "alerts": {"type": "array", "items": _ALERT},
        "suppressed_rationale": {
            "type": "array",
            "items": {"type": "string"},
            "description": "For each finding you chose NOT to alert on, one line saying why.",
        },
    },
    "required": ["narrative", "alerts", "suppressed_rationale"],
    "additionalProperties": False,
}
