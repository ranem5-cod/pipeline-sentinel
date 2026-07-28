"""Tool behavior and allowlist enforcement."""

from __future__ import annotations

import pytest

from pipeline_sentinel.contracts.common import AgentKind
from pipeline_sentinel.contracts.run import ErrorRecord
from pipeline_sentinel.scenarios.fixtures import cascading_latency, schema_drift
from pipeline_sentinel.tools.logs import normalize_message
from pipeline_sentinel.tools.registry import call_tool, is_tool_allowed, tool_schemas_for
from pipeline_sentinel.tools.runtime import ToolRuntime, set_tool_runtime


@pytest.fixture
def drift_window():
    window = schema_drift()
    set_tool_runtime(ToolRuntime(window))
    return window


def test_allowlist_blocks_cross_agent_tool_use(drift_window):
    # The alert strategist must not be able to read raw logs.
    assert not is_tool_allowed(AgentKind.ALERT_STRATEGIST, "search_logs")
    result = call_tool(AgentKind.ALERT_STRATEGIST, "search_logs", query="error")
    assert isinstance(result, ErrorRecord)
    assert result.code == "TOOL_NOT_ALLOWED"


def test_allowlist_permits_own_tools(drift_window):
    result = call_tool(AgentKind.LOG_ANALYST, "count_log_levels", by_stage=True)
    assert isinstance(result, dict)
    assert result["by_level"]["error"] == 3
    assert result["by_level"]["fatal"] == 1


def test_unknown_tool_is_rejected(drift_window):
    result = call_tool(AgentKind.LOG_ANALYST, "drop_production_table")
    assert isinstance(result, ErrorRecord)
    assert result.code == "TOOL_NOT_ALLOWED"


def test_bad_arguments_return_error_record_not_crash(drift_window):
    result = call_tool(AgentKind.LOG_ANALYST, "search_logs", nonexistent_kwarg=1)
    assert isinstance(result, ErrorRecord)
    assert result.code == "TOOL_BAD_ARGUMENTS"


def test_tool_schemas_are_scoped_to_allowlist():
    names = {s["name"] for s in tool_schemas_for(AgentKind.ALERT_STRATEGIST)}
    assert names == {"get_recent_alert_history"}


def test_error_signatures_collapse_volatile_values(drift_window):
    result = call_tool(AgentKind.LOG_ANALYST, "get_error_signatures")
    # Three identical AnalysisExceptions differing only by retry attempt should
    # collapse into a single signature.
    analysis = [s for s in result["signatures"] if "cannot resolve" in s["signature"]]
    assert len(analysis) == 1
    assert analysis[0]["count"] == 3


def test_normalize_message_strips_numbers_and_uuids():
    a = normalize_message("Row 8891 failed for id 3f2504e0-4f89-11d3-9a0c-0305e82c3301")
    b = normalize_message("Row 12 failed for id 7c9e6679-7425-40de-944b-e07fc1f90ae7")
    assert a == b


def test_search_logs_reports_truncation(drift_window):
    result = call_tool(AgentKind.LOG_ANALYST, "search_logs", limit=2)
    assert result["returned"] == 2
    assert result["truncated"] is True
    assert result["matched"] > 2


def test_schema_diff_detects_rename_as_add_plus_remove(drift_window):
    result = call_tool(AgentKind.PIPELINE_DEBUGGER, "compare_schema_to_baseline")
    orders = next(d for d in result["datasets"] if d["dataset"] == "orders_raw")
    assert orders["added_columns"] == ["order_amount_usd"]
    assert orders["removed_columns"] == ["amount_usd"]


def test_stage_dependencies_compute_downstream_closure(drift_window):
    result = call_tool(AgentKind.PIPELINE_DEBUGGER, "get_stage_dependencies")
    extract = next(s for s in result["stages"] if s["stage"] == "extract")
    assert extract["direct_downstream"] == ["validate"]
    assert extract["all_downstream"] == ["load", "publish", "transform", "validate"]


def test_stage_timings_expose_latency_ratio():
    set_tool_runtime(ToolRuntime(cascading_latency()))
    result = call_tool(AgentKind.PIPELINE_DEBUGGER, "get_stage_timings", stage="extract")
    row = result["stages"][0]
    # 402s current vs 42s baseline — a ~9.5x regression.
    assert row["duration_ratio"] > 9.0
