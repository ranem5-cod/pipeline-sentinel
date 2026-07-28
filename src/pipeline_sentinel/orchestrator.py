"""Sequential orchestration: log analysis -> pipeline debugging -> alerting.

Kept deliberately sequential rather than graph-based: each stage genuinely
depends on the previous one's output, so there is nothing to parallelize.
Failures degrade the run instead of aborting it — partial findings with no
root cause is still more useful to an on-call engineer than a stack trace.
"""

from __future__ import annotations

import logging

from pydantic import Field, ValidationError

from pipeline_sentinel.agents.alert_strategist import run_alert_strategist
from pipeline_sentinel.agents.engine import (
    BudgetExhausted,
    CredentialsMissing,
    EngineUnavailable,
    QuotaExhausted,
    build_engine,
)
from pipeline_sentinel.agents.log_analyst import run_log_analyst
from pipeline_sentinel.agents.pipeline_debugger import run_pipeline_debugger
from pipeline_sentinel.alerting.dispatcher import AlertDispatcher
from pipeline_sentinel.alerting.sinks import AlertSink
from pipeline_sentinel.constants import DEFAULT_PROVIDER
from pipeline_sentinel.contracts.alerts import AlertPolicy, DispatchSummary
from pipeline_sentinel.contracts.common import ErrorCategory, RunStatus, StrictModel
from pipeline_sentinel.contracts.findings import (
    AgentResult,
    Finding,
    RootCauseAssessment,
)
from pipeline_sentinel.contracts.observations import ObservationWindow
from pipeline_sentinel.contracts.run import (
    AuditEvent,
    BudgetLimits,
    BudgetUsage,
    ErrorRecord,
    RunIdentity,
    SentinelRequest,
)
from pipeline_sentinel.runtime.clock import get_clock
from pipeline_sentinel.runtime.ids import (
    generate_error_id,
    generate_event_id,
    generate_run_id,
)
from pipeline_sentinel.tools.runtime import ToolRuntime, set_tool_runtime

log = logging.getLogger(__name__)


class SentinelReport(StrictModel):
    """Everything one run produced."""

    identity: RunIdentity
    request: SentinelRequest
    status: RunStatus
    budget_usage: BudgetUsage
    findings: list[Finding] = Field(default_factory=list)
    assessment: RootCauseAssessment | None = None
    dispatch: DispatchSummary | None = None
    agent_results: list[AgentResult] = Field(default_factory=list)
    errors: list[ErrorRecord] = Field(default_factory=list)
    audit_events: list[AuditEvent] = Field(default_factory=list)


class Sentinel:
    def __init__(
        self,
        sinks: dict[str, AlertSink],
        policy: AlertPolicy | None = None,
        limits: BudgetLimits | None = None,
        client: object | None = None,
        model: str | None = None,
        provider: str = DEFAULT_PROVIDER,
    ) -> None:
        self._sinks = sinks
        self._policy = policy or AlertPolicy()
        self._limits = limits or BudgetLimits()
        self._client = client
        self._model = model
        self._provider = provider

    def run(self, request: SentinelRequest, window: ObservationWindow) -> SentinelReport:
        clock = get_clock()
        identity = RunIdentity(run_id=generate_run_id(), started_at=clock.now())
        usage = BudgetUsage()
        errors: list[ErrorRecord] = []
        events: list[AuditEvent] = []
        results: list[AgentResult] = []

        def audit(component: str, action: str, detail: str | None = None) -> None:
            events.append(
                AuditEvent(
                    event_id=generate_event_id(),
                    occurred_at=get_clock().now(),
                    component=component,
                    action=action,
                    detail=detail,
                )
            )

        def record_error(
            category: ErrorCategory, code: str, component: str, exc: Exception
        ) -> None:
            errors.append(
                ErrorRecord(
                    error_id=generate_error_id(),
                    category=category,
                    code=code,
                    message=str(exc),
                    component=component,
                    operation="run",
                    retryable=category
                    in (ErrorCategory.TRANSIENT_TOOL, ErrorCategory.RATE_LIMIT),
                    occurred_at=get_clock().now(),
                )
            )

        set_tool_runtime(ToolRuntime(window))
        audit("orchestrator", "run_started", f"pipeline={window.pipeline}")

        findings: list[Finding] = []

        # Client construction can fail on a missing SDK or absent credentials.
        # That is a configuration problem, not a crash.
        try:
            engine = build_engine(
                provider=self._provider,
                limits=self._limits,
                usage=usage,
                model=self._model,
                client=self._client,
            )
        except EngineUnavailable as exc:
            record_error(
                ErrorCategory.DEPENDENCY_UNAVAILABLE, "ENGINE_UNAVAILABLE", "orchestrator", exc
            )
            audit("orchestrator", "engine_unavailable", str(exc))
            return self._finalize(
                identity, request, RunStatus.FAILED, findings, None, None,
                results, usage, errors, events,
            )

        # --- Stage 1: log analysis -------------------------------------------
        try:
            audit("log_analyst", "started")
            log_result = run_log_analyst(engine, window)
            results.append(log_result)
            findings.extend(log_result.findings)
            audit("log_analyst", "completed", f"{len(log_result.findings)} findings")
        except BudgetExhausted as exc:
            record_error(ErrorCategory.BUDGET_EXHAUSTION, "BUDGET_EXHAUSTED", "log_analyst", exc)
            return self._finalize(
                identity, request, RunStatus.BUDGET_EXHAUSTED, findings, None, None,
                results, usage, errors, events,
            )
        except (CredentialsMissing, QuotaExhausted) as exc:
            # Every later agent would fail identically — stop here.
            record_error(
                ErrorCategory.DEPENDENCY_UNAVAILABLE, "ENGINE_UNAVAILABLE", "log_analyst", exc
            )
            audit("orchestrator", "aborted", "engine unusable")
            return self._finalize(
                identity, request, RunStatus.FAILED, findings, None, None,
                results, usage, errors, events,
            )
        except (EngineUnavailable, ValidationError, KeyError) as exc:
            record_error(
                ErrorCategory.MODEL_OUTPUT_VALIDATION, "LOG_ANALYSIS_FAILED", "log_analyst", exc
            )
            audit("log_analyst", "failed", str(exc))

        # --- Stage 2: root cause ---------------------------------------------
        assessment: RootCauseAssessment | None = None
        try:
            audit("pipeline_debugger", "started")
            debug_result = run_pipeline_debugger(engine, window, findings)
            results.append(debug_result)
            findings.extend(debug_result.findings)
            assessment = debug_result.assessment
            audit(
                "pipeline_debugger",
                "completed",
                f"{len(debug_result.findings)} new findings, "
                f"{len(assessment.hypotheses) if assessment else 0} hypotheses",
            )
        except BudgetExhausted as exc:
            record_error(
                ErrorCategory.BUDGET_EXHAUSTION, "BUDGET_EXHAUSTED", "pipeline_debugger", exc
            )
            return self._finalize(
                identity, request, RunStatus.BUDGET_EXHAUSTED, findings, None, None,
                results, usage, errors, events,
            )
        except (EngineUnavailable, ValidationError, KeyError) as exc:
            record_error(
                ErrorCategory.MODEL_OUTPUT_VALIDATION,
                "DEBUGGING_FAILED",
                "pipeline_debugger",
                exc,
            )
            audit("pipeline_debugger", "failed", str(exc))

        # Nothing found and nothing diagnosed — the healthy path. Skip alerting.
        if not findings:
            audit("orchestrator", "no_findings", "skipping alert stage")
            status = RunStatus.DEGRADED if errors else RunStatus.COMPLETED
            return self._finalize(
                identity, request, status, findings, assessment, DispatchSummary(),
                results, usage, errors, events,
            )

        # --- Stage 3: alerting -----------------------------------------------
        dispatch: DispatchSummary | None = None
        try:
            audit("alert_strategist", "started")
            alert_result, proposed = run_alert_strategist(
                engine, window.pipeline, findings, assessment
            )
            results.append(alert_result)
            usage.alerts += len(proposed)
            audit("alert_strategist", "completed", f"{len(proposed)} alerts proposed")

            dispatcher = AlertDispatcher(self._policy, self._sinks, dry_run=request.dry_run)
            dispatch = dispatcher.dispatch(proposed)
            audit(
                "dispatcher",
                "completed",
                f"{dispatch.delivered_count()} delivered, "
                f"{dispatch.suppressed_duplicates} deduped, "
                f"{dispatch.suppressed_rate_limited} throttled, "
                f"{dispatch.suppressed_below_threshold} below threshold",
            )
        except BudgetExhausted as exc:
            record_error(
                ErrorCategory.BUDGET_EXHAUSTION, "BUDGET_EXHAUSTED", "alert_strategist", exc
            )
            return self._finalize(
                identity, request, RunStatus.BUDGET_EXHAUSTED, findings, assessment, None,
                results, usage, errors, events,
            )
        except (EngineUnavailable, ValidationError, KeyError) as exc:
            record_error(
                ErrorCategory.MODEL_OUTPUT_VALIDATION,
                "ALERTING_FAILED",
                "alert_strategist",
                exc,
            )
            audit("alert_strategist", "failed", str(exc))

        status = RunStatus.DEGRADED if errors else RunStatus.COMPLETED
        return self._finalize(
            identity, request, status, findings, assessment, dispatch,
            results, usage, errors, events,
        )

    @staticmethod
    def _finalize(
        identity: RunIdentity,
        request: SentinelRequest,
        status: RunStatus,
        findings: list[Finding],
        assessment: RootCauseAssessment | None,
        dispatch: DispatchSummary | None,
        results: list[AgentResult],
        usage: BudgetUsage,
        errors: list[ErrorRecord],
        events: list[AuditEvent],
    ) -> SentinelReport:
        events.append(
            AuditEvent(
                event_id=generate_event_id(),
                occurred_at=get_clock().now(),
                component="orchestrator",
                action="run_finished",
                detail=status.value,
            )
        )
        return SentinelReport(
            identity=identity,
            request=request,
            status=status,
            findings=findings,
            assessment=assessment,
            dispatch=dispatch,
            agent_results=results,
            budget_usage=usage,
            errors=errors,
            audit_events=events,
        )
