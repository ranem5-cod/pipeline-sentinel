"""Request, budget, error, and audit contracts for a sentinel run."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from pipeline_sentinel.contracts.common import ErrorCategory, StrictModel


class SentinelRequest(StrictModel):
    """What the caller asks the system to investigate."""

    pipeline: str
    window_minutes: int = Field(default=60, ge=1, le=10_080)
    scenario: str | None = None
    provider: str | None = None
    dry_run: bool = False
    notes: str | None = None


class RunIdentity(StrictModel):
    run_id: str
    started_at: datetime


class BudgetLimits(StrictModel):
    """Hard ceilings. Exceeding any of these degrades the run rather than failing it."""

    max_llm_calls: int = Field(default=6, ge=0)
    max_tokens: int = Field(default=120_000, ge=0)
    max_alerts: int = Field(default=25, ge=0)


class BudgetUsage(StrictModel):
    llm_calls: int = 0
    tokens: int = 0
    alerts: int = 0

    def exceeds(self, limits: BudgetLimits) -> bool:
        return (
            self.llm_calls > limits.max_llm_calls
            or self.tokens > limits.max_tokens
            or self.alerts > limits.max_alerts
        )


class ErrorRecord(StrictModel):
    error_id: str
    category: ErrorCategory
    code: str
    message: str
    component: str
    operation: str
    retryable: bool
    occurred_at: datetime
    details: dict[str, str | int | float | bool] = Field(default_factory=dict)


class AuditEvent(StrictModel):
    event_id: str
    occurred_at: datetime
    component: str
    action: str
    detail: str | None = None
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)
