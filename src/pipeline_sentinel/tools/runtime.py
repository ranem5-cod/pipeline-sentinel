"""Holds the ObservationWindow the tools read from.

Mock-fixture design: tools never touch the network or disk at call time. A
scenario is loaded once into the runtime, and every tool call is a pure read
against that in-memory window.
"""

from __future__ import annotations

from pipeline_sentinel.contracts.observations import ObservationWindow


class ToolRuntime:
    def __init__(self, window: ObservationWindow) -> None:
        self._window = window
        self._alert_history: list[dict[str, str]] = []

    def get_window(self) -> ObservationWindow:
        return self._window

    def get_alert_history(self) -> list[dict[str, str]]:
        return list(self._alert_history)

    def record_alert(self, dedup_key: str, title: str, occurred_at: str) -> None:
        self._alert_history.append(
            {"dedup_key": dedup_key, "title": title, "occurred_at": occurred_at}
        )


_runtime: ToolRuntime | None = None


def get_tool_runtime() -> ToolRuntime:
    if _runtime is None:
        raise RuntimeError("tool runtime not initialized — call set_tool_runtime() first")
    return _runtime


def set_tool_runtime(runtime: ToolRuntime) -> None:
    global _runtime
    _runtime = runtime


def reset_tool_runtime() -> None:
    global _runtime
    _runtime = None
