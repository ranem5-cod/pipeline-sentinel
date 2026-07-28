"""Alert-history tool for the alert strategist."""

from __future__ import annotations

from typing import Any

from pipeline_sentinel.tools.runtime import get_tool_runtime


def get_recent_alert_history() -> dict[str, Any]:
    """Alerts already dispatched during this run."""
    history = get_tool_runtime().get_alert_history()
    return {"count": len(history), "alerts": history}
