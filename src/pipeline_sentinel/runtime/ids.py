"""ID generation with a deterministic mode for tests."""

from __future__ import annotations

import itertools
import uuid

_deterministic = False
_counters: dict[str, itertools.count] = {}


def set_deterministic(enabled: bool) -> None:
    """When enabled, IDs are sequential per-prefix instead of random."""
    global _deterministic, _counters
    _deterministic = enabled
    _counters = {}


def _generate(prefix: str) -> str:
    if _deterministic:
        counter = _counters.setdefault(prefix, itertools.count(1))
        return f"{prefix}-{next(counter):04d}"
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def generate_run_id() -> str:
    return _generate("run")


def generate_finding_id() -> str:
    return _generate("fnd")


def generate_alert_id() -> str:
    return _generate("alr")


def generate_error_id() -> str:
    return _generate("err")


def generate_event_id() -> str:
    return _generate("evt")
