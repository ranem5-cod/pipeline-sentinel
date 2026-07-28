"""Log analyst: triages the log stream into evidence-backed findings."""

from __future__ import annotations

from pipeline_sentinel.agents.engine import Engine
from pipeline_sentinel.agents.schemas import LOG_ANALYST_SCHEMA
from pipeline_sentinel.contracts.common import AgentKind, FindingKind, Severity
from pipeline_sentinel.contracts.findings import AgentResult, Evidence, Finding
from pipeline_sentinel.contracts.observations import ObservationWindow
from pipeline_sentinel.runtime.clock import get_clock
from pipeline_sentinel.runtime.ids import generate_finding_id

SYSTEM = """You are a log triage analyst for data pipelines. You read a bounded \
window of pipeline logs and report what is actually wrong.

Method — follow this order:
1. Call count_log_levels with by_stage=true to see where errors concentrate.
2. Call get_error_signatures to group failures into recurring signatures.
3. Call search_logs to pull the verbatim lines behind each signature.
4. Call get_metrics only when you need to quantify a latency or throughput claim.

Rules that matter:
- Every finding must carry at least one evidence entry whose `sample` holds \
verbatim log lines you actually retrieved. Never paraphrase a log line into the \
sample field, and never invent one.
- Report only what the data shows. If the logs are quiet, return an empty \
findings list — a clean window is a valid answer, not a failure.
- Severity reflects operational impact, not log level. A single FATAL that \
aborted the run outranks two hundred retryable WARNs.
- Do not diagnose root cause here. Another agent does that. Your job is to say \
precisely what was observed and where.
- Deduplicate: one finding per distinct failure mode, not one per log line.

Lead your narrative with the outcome — what happened — then the supporting detail."""

_KIND_TO_ENUM = {k.value: k for k in FindingKind}
_SEVERITY_TO_ENUM = {s.value: s for s in Severity}


def _build_prompt(window: ObservationWindow) -> str:
    return (
        f"Pipeline: {window.pipeline}\n"
        f"Window: {window.window_start.isoformat()} to {window.window_end.isoformat()}\n"
        f"Log records available: {len(window.logs)}\n"
        f"Metric samples available: {len(window.metrics)}\n\n"
        "Triage this window. Use your tools to gather evidence, then report findings."
    )


def parse_findings(payload: dict, pipeline: str) -> list[Finding]:
    """Convert raw model output into validated Finding contracts."""
    now = get_clock().now()
    findings: list[Finding] = []

    for raw in payload.get("findings", []):
        evidence = [
            Evidence(
                source=e["source"],
                detail=e["detail"],
                sample=list(e.get("sample", []))[:5],
            )
            for e in raw.get("evidence", [])
        ]
        if not evidence:
            # Schema requires minItems 1, but never trust it blindly — a finding
            # without evidence is exactly what this system exists to prevent.
            continue

        findings.append(
            Finding(
                finding_id=generate_finding_id(),
                kind=_KIND_TO_ENUM[raw["kind"]],
                severity=_SEVERITY_TO_ENUM[raw["severity"]],
                title=raw["title"][:120],
                description=raw["description"],
                pipeline=pipeline,
                stage=raw.get("stage"),
                detected_at=now,
                evidence=evidence,
            )
        )

    return findings


def run_log_analyst(engine: Engine, window: ObservationWindow) -> AgentResult:
    """Analyze the log stream and return evidence-backed findings."""
    response = engine.run(
        agent=AgentKind.LOG_ANALYST,
        system=SYSTEM,
        user_prompt=_build_prompt(window),
        output_schema=LOG_ANALYST_SCHEMA,
    )

    return AgentResult(
        agent=AgentKind.LOG_ANALYST,
        findings=parse_findings(response.parsed, window.pipeline),
        narrative=response.parsed.get("narrative"),
        used_llm=True,
        tokens_used=response.tokens_used,
    )
