"""Alert, routing, and delivery contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from pipeline_sentinel.contracts.common import (
    DeliveryStatus,
    Severity,
    SinkKind,
    StrictModel,
)


class Alert(StrictModel):
    """A dispatch-ready alert built from one or more findings."""

    alert_id: str
    dedup_key: str
    severity: Severity
    title: str
    summary: str
    pipeline: str
    stage: str | None = None
    created_at: datetime
    finding_ids: list[str] = Field(default_factory=list)
    remediation_steps: list[str] = Field(default_factory=list)
    runbook_url: str | None = None
    annotations: dict[str, str] = Field(default_factory=dict)


class RoutingRule(StrictModel):
    """Routes alerts at or above `min_severity` to a set of sinks."""

    name: str
    min_severity: Severity
    sinks: list[str] = Field(min_length=1)
    pipelines: list[str] = Field(default_factory=list)

    def matches(self, alert: Alert, severity_order: dict[Severity, int]) -> bool:
        if severity_order[alert.severity] < severity_order[self.min_severity]:
            return False
        if self.pipelines and alert.pipeline not in self.pipelines:
            return False
        return True


class AlertPolicy(StrictModel):
    """Dedup, throttle, and routing configuration."""

    dedup_window_seconds: int = Field(default=3600, ge=0)
    max_alerts_per_window: int = Field(default=10, ge=1)
    rate_limit_window_seconds: int = Field(default=3600, ge=1)
    min_dispatch_severity: Severity = Severity.MEDIUM
    routing_rules: list[RoutingRule] = Field(default_factory=list)


class DeliveryReceipt(StrictModel):
    """Outcome of attempting to deliver one alert to one sink."""

    alert_id: str
    sink: str
    sink_kind: SinkKind
    status: DeliveryStatus
    attempted_at: datetime
    detail: str | None = None


class DispatchSummary(StrictModel):
    """Aggregate outcome of an alerting pass."""

    alerts: list[Alert] = Field(default_factory=list)
    receipts: list[DeliveryReceipt] = Field(default_factory=list)
    suppressed_duplicates: int = 0
    suppressed_rate_limited: int = 0
    suppressed_below_threshold: int = 0

    def delivered_count(self) -> int:
        return sum(1 for r in self.receipts if r.status == DeliveryStatus.DELIVERED)

    def failed_count(self) -> int:
        return sum(1 for r in self.receipts if r.status == DeliveryStatus.FAILED)
