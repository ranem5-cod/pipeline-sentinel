"""Raw observation contracts: log records, pipeline runs, metric points."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from pipeline_sentinel.contracts.common import LogLevel, StageStatus, StrictModel


class LogRecord(StrictModel):
    """A single structured log line emitted by a pipeline stage."""

    timestamp: datetime
    level: LogLevel
    service: str
    stage: str | None = None
    message: str
    run_id: str | None = None
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)


class MetricPoint(StrictModel):
    """A single metric sample."""

    timestamp: datetime
    name: str
    value: float
    unit: str | None = None
    stage: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)


class StageRun(StrictModel):
    """Execution record for one stage of a pipeline run."""

    stage: str
    status: StageStatus
    started_at: datetime
    ended_at: datetime | None = None
    duration_seconds: float | None = None
    rows_in: int | None = None
    rows_out: int | None = None
    error_message: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class PipelineRun(StrictModel):
    """A single end-to-end pipeline execution."""

    run_id: str
    pipeline: str
    started_at: datetime
    ended_at: datetime | None = None
    status: StageStatus
    stages: list[StageRun] = Field(default_factory=list)

    def stage_by_name(self, name: str) -> StageRun | None:
        return next((s for s in self.stages if s.stage == name), None)

    def failed_stages(self) -> list[StageRun]:
        return [s for s in self.stages if s.status in (StageStatus.FAILED, StageStatus.TIMED_OUT)]


class SchemaSnapshot(StrictModel):
    """Column-level schema for a dataset at a point in time."""

    dataset: str
    captured_at: datetime
    columns: dict[str, str]
    row_count: int | None = None
    null_rates: dict[str, float] = Field(default_factory=dict)


class ObservationWindow(StrictModel):
    """Everything the agents are allowed to look at for one investigation."""

    pipeline: str
    window_start: datetime
    window_end: datetime
    logs: list[LogRecord] = Field(default_factory=list)
    metrics: list[MetricPoint] = Field(default_factory=list)
    runs: list[PipelineRun] = Field(default_factory=list)
    schemas: list[SchemaSnapshot] = Field(default_factory=list)
    baseline_runs: list[PipelineRun] = Field(default_factory=list)
    baseline_schemas: list[SchemaSnapshot] = Field(default_factory=list)
