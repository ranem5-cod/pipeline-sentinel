"""Tool registry with allowlist enforcement."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipeline_sentinel.constants import AGENT_ALLOWLISTS
from pipeline_sentinel.contracts.common import AgentKind, ErrorCategory
from pipeline_sentinel.contracts.run import ErrorRecord
from pipeline_sentinel.runtime.clock import get_clock
from pipeline_sentinel.runtime.ids import generate_error_id
from pipeline_sentinel.tools import alerts as alert_tools
from pipeline_sentinel.tools import logs, pipeline

TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "search_logs": logs.search_logs,
    "count_log_levels": logs.count_log_levels,
    "get_error_signatures": logs.get_error_signatures,
    "get_metrics": logs.get_metrics,
    "get_pipeline_runs": pipeline.get_pipeline_runs,
    "get_stage_timings": pipeline.get_stage_timings,
    "get_stage_dependencies": pipeline.get_stage_dependencies,
    "compare_schema_to_baseline": pipeline.compare_schema_to_baseline,
    "get_baseline_stats": pipeline.get_baseline_stats,
    "get_recent_alert_history": alert_tools.get_recent_alert_history,
}


def is_tool_allowed(agent: AgentKind, tool_name: str) -> bool:
    return tool_name in AGENT_ALLOWLISTS.get(agent.value, frozenset())


def call_tool(agent: AgentKind, tool_name: str, **kwargs: Any) -> dict[str, Any] | ErrorRecord:
    """Dispatch a tool call, refusing anything outside the agent's allowlist."""
    if not is_tool_allowed(agent, tool_name):
        return ErrorRecord(
            error_id=generate_error_id(),
            category=ErrorCategory.POLICY_DENIAL,
            code="TOOL_NOT_ALLOWED",
            message=f"Tool {tool_name} not in allowlist for {agent.value}",
            component="tool_registry",
            operation="call_tool",
            retryable=False,
            occurred_at=get_clock().now(),
            details={"tool": tool_name, "agent": agent.value},
        )

    tool_fn = TOOL_FUNCTIONS.get(tool_name)
    if tool_fn is None:
        return ErrorRecord(
            error_id=generate_error_id(),
            category=ErrorCategory.VALIDATION,
            code="TOOL_NOT_FOUND",
            message=f"Tool {tool_name} is not registered",
            component="tool_registry",
            operation="call_tool",
            retryable=False,
            occurred_at=get_clock().now(),
            details={"tool": tool_name},
        )

    try:
        return tool_fn(**kwargs)
    except TypeError as exc:
        return ErrorRecord(
            error_id=generate_error_id(),
            category=ErrorCategory.VALIDATION,
            code="TOOL_BAD_ARGUMENTS",
            message=str(exc),
            component="tool_registry",
            operation=tool_name,
            retryable=False,
            occurred_at=get_clock().now(),
            details={"tool": tool_name},
        )
    except Exception as exc:  # noqa: BLE001 — tools must never crash the run
        return ErrorRecord(
            error_id=generate_error_id(),
            category=ErrorCategory.PERMANENT_TOOL,
            code="TOOL_EXECUTION_FAILED",
            message=str(exc),
            component="tool_registry",
            operation=tool_name,
            retryable=False,
            occurred_at=get_clock().now(),
            details={"tool": tool_name},
        )


def tool_schemas_for(agent: AgentKind) -> list[dict[str, Any]]:
    """JSON-schema tool definitions, scoped to the agent's allowlist."""
    allowed = AGENT_ALLOWLISTS.get(agent.value, frozenset())
    return [schema for schema in _ALL_SCHEMAS if schema["name"] in allowed]


_ALL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_logs",
        "description": (
            "Search log records in the observation window. Call this when you need the "
            "actual log lines behind an anomaly — always cite them as evidence rather "
            "than describing errors from memory."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Case-insensitive substring match on the message.",
                },
                "level": {
                    "type": "string",
                    "enum": ["debug", "info", "warn", "error", "fatal"],
                    "description": "Restrict to one log level.",
                },
                "stage": {"type": "string", "description": "Restrict to one pipeline stage."},
                "limit": {"type": "integer", "description": "Max records to return (default 50)."},
            },
            "required": [],
        },
    },
    {
        "name": "count_log_levels",
        "description": (
            "Return counts of each log level, optionally bucketed per stage. Call this "
            "first to see where errors concentrate before searching individual lines."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "by_stage": {"type": "boolean", "description": "Break counts down per stage."},
            },
            "required": [],
        },
    },
    {
        "name": "get_error_signatures",
        "description": (
            "Group error and fatal logs into normalized signatures with counts. Call this "
            "to identify recurring failure modes and spot signatures absent from baseline."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Max signatures to return (default 20).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "get_metrics",
        "description": (
            "Fetch metric samples with min/max/mean per metric name. Call this to quantify "
            "latency, throughput, or resource claims."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Metric names to include; omit for all.",
                },
                "stage": {"type": "string", "description": "Restrict to one stage."},
            },
            "required": [],
        },
    },
    {
        "name": "get_pipeline_runs",
        "description": (
            "List pipeline runs in the window with per-stage status. Call this to establish "
            "which run failed and at which stage before hypothesizing causes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["success", "running", "failed", "skipped", "timed_out"],
                    "description": "Restrict to runs with this status.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "get_stage_timings",
        "description": (
            "Per-stage duration and row counts for the current window versus baseline. Call "
            "this to locate latency regressions and throughput drops."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "stage": {"type": "string", "description": "Restrict to one stage."},
            },
            "required": [],
        },
    },
    {
        "name": "get_stage_dependencies",
        "description": (
            "Return the stage dependency graph. Call this to determine blast radius — which "
            "downstream stages are affected by a failing upstream stage."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "compare_schema_to_baseline",
        "description": (
            "Diff current dataset schemas against baseline: added, removed, and retyped "
            "columns plus null-rate shifts. Call this whenever a data-quality or parsing "
            "failure is suspected."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dataset": {"type": "string", "description": "Restrict to one dataset."},
            },
            "required": [],
        },
    },
    {
        "name": "get_baseline_stats",
        "description": (
            "Aggregate baseline statistics (mean duration and rows per stage) from healthy "
            "historical runs. Call this to establish what 'normal' looks like before "
            "claiming a regression."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_recent_alert_history",
        "description": (
            "Alerts already dispatched in this run. Call this before proposing new alerts "
            "so you do not duplicate an existing page."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
]
