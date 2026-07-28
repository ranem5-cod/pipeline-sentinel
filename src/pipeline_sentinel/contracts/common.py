"""Shared enums and base model configuration."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=False, str_strip_whitespace=True)


class Severity(StrEnum):
    """Ordered severity. Use SEVERITY_ORDER for comparisons."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_ORDER: dict[Severity, int] = {
    Severity.INFO: 0,
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}


class LogLevel(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"
    FATAL = "fatal"


class StageStatus(StrEnum):
    SUCCESS = "success"
    RUNNING = "running"
    FAILED = "failed"
    SKIPPED = "skipped"
    TIMED_OUT = "timed_out"


class AgentKind(StrEnum):
    LOG_ANALYST = "log_analyst"
    PIPELINE_DEBUGGER = "pipeline_debugger"
    ALERT_STRATEGIST = "alert_strategist"


class FindingKind(StrEnum):
    ERROR_SPIKE = "error_spike"
    NEW_ERROR_SIGNATURE = "new_error_signature"
    LATENCY_REGRESSION = "latency_regression"
    THROUGHPUT_DROP = "throughput_drop"
    SCHEMA_DRIFT = "schema_drift"
    DATA_QUALITY = "data_quality"
    STAGE_FAILURE = "stage_failure"
    UPSTREAM_DEPENDENCY = "upstream_dependency"
    RESOURCE_EXHAUSTION = "resource_exhaustion"


class RunStatus(StrEnum):
    RECEIVED = "received"
    ANALYZING_LOGS = "analyzing_logs"
    DEBUGGING_PIPELINE = "debugging_pipeline"
    PLANNING_ALERTS = "planning_alerts"
    DISPATCHING = "dispatching"
    COMPLETED = "completed"
    DEGRADED = "degraded"
    FAILED = "failed"
    BUDGET_EXHAUSTED = "budget_exhausted"


class ErrorCategory(StrEnum):
    VALIDATION = "validation"
    POLICY_DENIAL = "policy_denial"
    TRANSIENT_TOOL = "transient_tool"
    PERMANENT_TOOL = "permanent_tool"
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    MODEL_OUTPUT_VALIDATION = "model_output_validation"
    BUDGET_EXHAUSTION = "budget_exhaustion"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"
    DELIVERY_FAILURE = "delivery_failure"
    INTERNAL = "internal"


class SinkKind(StrEnum):
    CONSOLE = "console"
    WEBHOOK = "webhook"


class DeliveryStatus(StrEnum):
    DELIVERED = "delivered"
    SUPPRESSED_DUPLICATE = "suppressed_duplicate"
    SUPPRESSED_RATE_LIMIT = "suppressed_rate_limit"
    FAILED = "failed"
