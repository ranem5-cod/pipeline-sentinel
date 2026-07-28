"""Helpers for constructing scenario fixtures concisely."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pipeline_sentinel.contracts.common import LogLevel, StageStatus
from pipeline_sentinel.contracts.observations import (
    LogRecord,
    MetricPoint,
    PipelineRun,
    SchemaSnapshot,
    StageRun,
)

BASE_TIME = datetime(2026, 3, 14, 2, 0, tzinfo=UTC)

# The canonical stage graph used across scenarios.
STAGE_GRAPH: dict[str, list[str]] = {
    "extract": [],
    "validate": ["extract"],
    "transform": ["validate"],
    "load": ["transform"],
    "publish": ["load"],
}


def at(minutes: float) -> datetime:
    return BASE_TIME + timedelta(minutes=minutes)


def log(
    minutes: float,
    level: LogLevel,
    stage: str,
    message: str,
    run_id: str = "run-current",
    service: str = "orchestrator",
    **attributes: str | int | float | bool,
) -> LogRecord:
    return LogRecord(
        timestamp=at(minutes),
        level=level,
        service=service,
        stage=stage,
        message=message,
        run_id=run_id,
        attributes=dict(attributes),
    )


def metric(
    minutes: float,
    name: str,
    value: float,
    stage: str | None = None,
    unit: str | None = None,
) -> MetricPoint:
    return MetricPoint(
        timestamp=at(minutes), name=name, value=value, unit=unit, stage=stage
    )


def stage(
    name: str,
    status: StageStatus,
    start_minutes: float,
    duration_seconds: float | None,
    rows_in: int | None = None,
    rows_out: int | None = None,
    error_message: str | None = None,
) -> StageRun:
    ended = (
        at(start_minutes) + timedelta(seconds=duration_seconds)
        if duration_seconds is not None
        else None
    )
    return StageRun(
        stage=name,
        status=status,
        started_at=at(start_minutes),
        ended_at=ended,
        duration_seconds=duration_seconds,
        rows_in=rows_in,
        rows_out=rows_out,
        error_message=error_message,
        depends_on=STAGE_GRAPH.get(name, []),
    )


def run(
    run_id: str,
    pipeline: str,
    status: StageStatus,
    stages: list[StageRun],
    start_minutes: float = 0.0,
) -> PipelineRun:
    ended = max((s.ended_at for s in stages if s.ended_at), default=None)
    return PipelineRun(
        run_id=run_id,
        pipeline=pipeline,
        started_at=at(start_minutes),
        ended_at=ended,
        status=status,
        stages=stages,
    )


def healthy_baseline(pipeline: str, count: int = 3) -> list[PipelineRun]:
    """A few clean historical runs to compare against."""
    runs = []
    for i in range(count):
        offset = -60.0 * (count - i)
        runs.append(
            run(
                run_id=f"run-baseline-{i}",
                pipeline=pipeline,
                status=StageStatus.SUCCESS,
                start_minutes=offset,
                stages=[
                    stage("extract", StageStatus.SUCCESS, offset, 42.0, 500_000, 500_000),
                    stage("validate", StageStatus.SUCCESS, offset + 1, 18.0, 500_000, 498_500),
                    stage("transform", StageStatus.SUCCESS, offset + 2, 96.0, 498_500, 498_500),
                    stage("load", StageStatus.SUCCESS, offset + 4, 55.0, 498_500, 498_500),
                    stage("publish", StageStatus.SUCCESS, offset + 5, 12.0, 498_500, 498_500),
                ],
            )
        )
    return runs


def schema(
    dataset: str,
    columns: dict[str, str],
    minutes: float = 0.0,
    row_count: int | None = None,
    null_rates: dict[str, float] | None = None,
) -> SchemaSnapshot:
    return SchemaSnapshot(
        dataset=dataset,
        captured_at=at(minutes),
        columns=columns,
        row_count=row_count,
        null_rates=null_rates or {},
    )


BASELINE_ORDERS_COLUMNS: dict[str, str] = {
    "order_id": "string",
    "customer_id": "string",
    "order_ts": "timestamp",
    "amount_usd": "decimal(12,2)",
    "status": "string",
    "region": "string",
}
