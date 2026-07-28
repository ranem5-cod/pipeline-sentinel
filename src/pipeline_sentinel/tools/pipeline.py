"""Pipeline-oriented tools: runs, timings, dependencies, schema drift."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from pipeline_sentinel.contracts.observations import PipelineRun, SchemaSnapshot
from pipeline_sentinel.tools.runtime import get_tool_runtime


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def get_pipeline_runs(status: str | None = None) -> dict[str, Any]:
    """Runs in the window with per-stage status."""
    runs = get_tool_runtime().get_window().runs
    if status:
        runs = [r for r in runs if r.status.value == status]

    return {
        "count": len(runs),
        "runs": [
            {
                "run_id": r.run_id,
                "pipeline": r.pipeline,
                "status": r.status.value,
                "started_at": r.started_at.isoformat(),
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
                "stages": [
                    {
                        "stage": s.stage,
                        "status": s.status.value,
                        "duration_seconds": s.duration_seconds,
                        "rows_in": s.rows_in,
                        "rows_out": s.rows_out,
                        "error_message": s.error_message,
                    }
                    for s in r.stages
                ],
            }
            for r in runs
        ],
    }


def _stage_stats(runs: list[PipelineRun]) -> dict[str, dict[str, Any]]:
    durations: dict[str, list[float]] = defaultdict(list)
    rows_out: dict[str, list[float]] = defaultdict(list)

    for run in runs:
        for stage in run.stages:
            if stage.duration_seconds is not None:
                durations[stage.stage].append(stage.duration_seconds)
            if stage.rows_out is not None:
                rows_out[stage.stage].append(float(stage.rows_out))

    stages = set(durations) | set(rows_out)
    return {
        stage: {
            "mean_duration_seconds": _mean(durations.get(stage, [])),
            "mean_rows_out": _mean(rows_out.get(stage, [])),
            "samples": max(len(durations.get(stage, [])), len(rows_out.get(stage, []))),
        }
        for stage in sorted(stages)
    }


def get_stage_timings(stage: str | None = None) -> dict[str, Any]:
    """Current vs baseline duration and row counts per stage."""
    window = get_tool_runtime().get_window()
    current = _stage_stats(window.runs)
    baseline = _stage_stats(window.baseline_runs)

    stages = sorted(set(current) | set(baseline))
    if stage:
        stages = [s for s in stages if s == stage]

    rows = []
    for name in stages:
        cur = current.get(name, {})
        base = baseline.get(name, {})
        cur_duration = cur.get("mean_duration_seconds")
        base_duration = base.get("mean_duration_seconds")
        cur_rows = cur.get("mean_rows_out")
        base_rows = base.get("mean_rows_out")

        rows.append(
            {
                "stage": name,
                "current_mean_duration_seconds": cur_duration,
                "baseline_mean_duration_seconds": base_duration,
                "duration_ratio": (
                    cur_duration / base_duration
                    if cur_duration is not None and base_duration
                    else None
                ),
                "current_mean_rows_out": cur_rows,
                "baseline_mean_rows_out": base_rows,
                "rows_ratio": (
                    cur_rows / base_rows if cur_rows is not None and base_rows else None
                ),
            }
        )

    return {"stages": rows}


def get_stage_dependencies() -> dict[str, Any]:
    """Dependency graph plus downstream closure for blast-radius reasoning."""
    window = get_tool_runtime().get_window()

    depends_on: dict[str, set[str]] = defaultdict(set)
    for run in window.runs:
        for stage in run.stages:
            depends_on[stage.stage].update(stage.depends_on)

    downstream: dict[str, set[str]] = defaultdict(set)
    for stage, parents in depends_on.items():
        for parent in parents:
            downstream[parent].add(stage)

    def closure(start: str) -> list[str]:
        seen: set[str] = set()
        queue = list(downstream.get(start, set()))
        while queue:
            node = queue.pop()
            if node in seen:
                continue
            seen.add(node)
            queue.extend(downstream.get(node, set()))
        return sorted(seen)

    return {
        "stages": [
            {
                "stage": stage,
                "depends_on": sorted(depends_on.get(stage, set())),
                "direct_downstream": sorted(downstream.get(stage, set())),
                "all_downstream": closure(stage),
            }
            for stage in sorted(set(depends_on) | set(downstream))
        ]
    }


def _latest_by_dataset(snapshots: list[SchemaSnapshot]) -> dict[str, SchemaSnapshot]:
    latest: dict[str, SchemaSnapshot] = {}
    for snapshot in snapshots:
        existing = latest.get(snapshot.dataset)
        if existing is None or snapshot.captured_at > existing.captured_at:
            latest[snapshot.dataset] = snapshot
    return latest


def compare_schema_to_baseline(dataset: str | None = None) -> dict[str, Any]:
    """Diff current schemas against baseline: adds, removes, retypes, null shifts."""
    window = get_tool_runtime().get_window()
    current = _latest_by_dataset(window.schemas)
    baseline = _latest_by_dataset(window.baseline_schemas)

    datasets = sorted(set(current) | set(baseline))
    if dataset:
        datasets = [d for d in datasets if d == dataset]

    diffs = []
    for name in datasets:
        cur = current.get(name)
        base = baseline.get(name)
        if cur is None or base is None:
            diffs.append(
                {
                    "dataset": name,
                    "comparable": False,
                    "reason": (
                        "missing current snapshot" if cur is None else "missing baseline snapshot"
                    ),
                }
            )
            continue

        added = sorted(set(cur.columns) - set(base.columns))
        removed = sorted(set(base.columns) - set(cur.columns))
        retyped = [
            {"column": col, "baseline_type": base.columns[col], "current_type": cur.columns[col]}
            for col in sorted(set(cur.columns) & set(base.columns))
            if cur.columns[col] != base.columns[col]
        ]
        null_shifts = [
            {
                "column": col,
                "baseline_null_rate": base.null_rates.get(col, 0.0),
                "current_null_rate": cur.null_rates[col],
                "delta": cur.null_rates[col] - base.null_rates.get(col, 0.0),
            }
            for col in sorted(cur.null_rates)
            if abs(cur.null_rates[col] - base.null_rates.get(col, 0.0)) >= 0.05
        ]

        diffs.append(
            {
                "dataset": name,
                "comparable": True,
                "added_columns": added,
                "removed_columns": removed,
                "retyped_columns": retyped,
                "null_rate_shifts": null_shifts,
                "current_row_count": cur.row_count,
                "baseline_row_count": base.row_count,
            }
        )

    return {"datasets": diffs}


def get_baseline_stats() -> dict[str, Any]:
    """Aggregate baseline stats from healthy historical runs."""
    window = get_tool_runtime().get_window()
    stats = _stage_stats(window.baseline_runs)
    return {
        "baseline_run_count": len(window.baseline_runs),
        "stages": [
            {
                "stage": stage,
                "mean_duration_seconds": values["mean_duration_seconds"],
                "mean_rows_out": values["mean_rows_out"],
                "samples": values["samples"],
            }
            for stage, values in stats.items()
        ],
    }
