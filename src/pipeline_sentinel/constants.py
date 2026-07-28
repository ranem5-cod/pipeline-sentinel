"""Tool allowlists and model configuration."""

from __future__ import annotations

from pipeline_sentinel.contracts.common import AgentKind

# Per-provider default models. Override with --model or PIPELINE_SENTINEL_MODEL.
DEFAULT_OPENAI_MODEL = "gpt-5"
DEFAULT_GEMINI_MODEL = "gemini-flash-latest"
DEFAULT_PROVIDER = "gemini"

# reasoning_effort per agent. Log triage is mechanical; root-cause analysis is not.
# OpenAI accepts "minimal" | "low" | "medium" | "high".
AGENT_EFFORT: dict[str, str] = {
    AgentKind.LOG_ANALYST.value: "medium",
    AgentKind.PIPELINE_DEBUGGER.value: "high",
    AgentKind.ALERT_STRATEGIST.value: "low",
}

# Each agent may only call the tools listed here. Enforced in tools/registry.py.
AGENT_ALLOWLISTS: dict[str, frozenset[str]] = {
    AgentKind.LOG_ANALYST.value: frozenset(
        {
            "search_logs",
            "count_log_levels",
            "get_error_signatures",
            "get_metrics",
        }
    ),
    AgentKind.PIPELINE_DEBUGGER.value: frozenset(
        {
            "get_pipeline_runs",
            "get_stage_timings",
            "get_stage_dependencies",
            "compare_schema_to_baseline",
            "get_baseline_stats",
            "search_logs",
        }
    ),
    AgentKind.ALERT_STRATEGIST.value: frozenset(
        {
            "get_recent_alert_history",
        }
    ),
}

# Anything above this row count is treated as a full-table scan by the detectors.
DEFAULT_THROUGHPUT_DROP_RATIO = 0.5
DEFAULT_LATENCY_REGRESSION_RATIO = 2.0
DEFAULT_ERROR_SPIKE_RATIO = 3.0
DEFAULT_ERROR_SPIKE_MIN_COUNT = 5
DEFAULT_NULL_RATE_THRESHOLD = 0.2
