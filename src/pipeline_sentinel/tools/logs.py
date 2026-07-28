"""Log-oriented tools: search, level counts, error signatures, metrics."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from pipeline_sentinel.tools.runtime import get_tool_runtime

# Replace volatile substrings so "row 8891 failed" and "row 12 failed" collapse
# into one signature.
_NORMALIZERS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
        "<uuid>",
    ),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\S*"), "<timestamp>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b\d+\.\d+\b"), "<float>"),
    (re.compile(r"\b\d+\b"), "<num>"),
    (re.compile(r"'[^']*'"), "'<str>'"),
    (re.compile(r'"[^"]*"'), '"<str>"'),
]


def normalize_message(message: str) -> str:
    """Collapse a log message to a stable signature."""
    out = message
    for pattern, replacement in _NORMALIZERS:
        out = pattern.sub(replacement, out)
    return out.strip()


def search_logs(
    query: str | None = None,
    level: str | None = None,
    stage: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Substring search over the window's log records."""
    records = get_tool_runtime().get_window().logs

    if level:
        records = [r for r in records if r.level.value == level]
    if stage:
        records = [r for r in records if r.stage == stage]
    if query:
        needle = query.lower()
        records = [r for r in records if needle in r.message.lower()]

    matched = len(records)
    selected = records[:limit]

    return {
        "matched": matched,
        "returned": len(selected),
        "truncated": matched > len(selected),
        "records": [
            {
                "timestamp": r.timestamp.isoformat(),
                "level": r.level.value,
                "service": r.service,
                "stage": r.stage,
                "message": r.message,
                "run_id": r.run_id,
                "attributes": r.attributes,
            }
            for r in selected
        ],
    }


def count_log_levels(by_stage: bool = False) -> dict[str, Any]:
    """Counts per level, optionally broken down per stage."""
    records = get_tool_runtime().get_window().logs
    totals = Counter(r.level.value for r in records)

    result: dict[str, Any] = {"total_records": len(records), "by_level": dict(totals)}

    if by_stage:
        per_stage: dict[str, Counter[str]] = defaultdict(Counter)
        for r in records:
            per_stage[r.stage or "<unassigned>"][r.level.value] += 1
        result["by_stage"] = {stage: dict(counts) for stage, counts in per_stage.items()}

    return result


def get_error_signatures(limit: int = 20) -> dict[str, Any]:
    """Group error/fatal logs into normalized signatures, ranked by count."""
    window = get_tool_runtime().get_window()
    errors = [r for r in window.logs if r.level.value in ("error", "fatal")]

    grouped: dict[str, dict[str, Any]] = {}
    for record in errors:
        signature = normalize_message(record.message)
        entry = grouped.setdefault(
            signature,
            {
                "signature": signature,
                "count": 0,
                "stages": set(),
                "first_seen": record.timestamp,
                "last_seen": record.timestamp,
                "samples": [],
            },
        )
        entry["count"] += 1
        if record.stage:
            entry["stages"].add(record.stage)
        entry["first_seen"] = min(entry["first_seen"], record.timestamp)
        entry["last_seen"] = max(entry["last_seen"], record.timestamp)
        if len(entry["samples"]) < 3:
            entry["samples"].append(record.message)

    ranked = sorted(grouped.values(), key=lambda e: e["count"], reverse=True)[:limit]

    return {
        "total_error_records": len(errors),
        "distinct_signatures": len(grouped),
        "signatures": [
            {
                "signature": e["signature"],
                "count": e["count"],
                "stages": sorted(e["stages"]),
                "first_seen": e["first_seen"].isoformat(),
                "last_seen": e["last_seen"].isoformat(),
                "samples": e["samples"],
            }
            for e in ranked
        ],
    }


def get_metrics(names: list[str] | None = None, stage: str | None = None) -> dict[str, Any]:
    """Metric samples summarized per name."""
    points = get_tool_runtime().get_window().metrics

    if stage:
        points = [p for p in points if p.stage == stage]
    if names:
        wanted = set(names)
        points = [p for p in points if p.name in wanted]

    grouped: dict[str, list[float]] = defaultdict(list)
    units: dict[str, str | None] = {}
    for point in points:
        grouped[point.name].append(point.value)
        units.setdefault(point.name, point.unit)

    return {
        "metrics": [
            {
                "name": name,
                "unit": units.get(name),
                "count": len(values),
                "min": min(values),
                "max": max(values),
                "mean": sum(values) / len(values),
                "latest": values[-1],
            }
            for name, values in sorted(grouped.items())
        ]
    }
