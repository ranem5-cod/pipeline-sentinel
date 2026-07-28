"""Shared fixtures. Every test runs on a fixed clock and deterministic IDs."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pipeline_sentinel.runtime import clock as clock_module
from pipeline_sentinel.runtime import ids as ids_module
from pipeline_sentinel.tools import runtime as tool_runtime


@pytest.fixture(autouse=True)
def deterministic_runtime():
    fixed = clock_module.FixedClock(datetime(2026, 3, 14, 3, 0, tzinfo=UTC))
    clock_module.set_clock(fixed)
    ids_module.set_deterministic(True)
    yield fixed
    clock_module.reset_clock()
    ids_module.set_deterministic(False)
    tool_runtime.reset_tool_runtime()


@pytest.fixture
def fixed_clock(deterministic_runtime):
    return deterministic_runtime
