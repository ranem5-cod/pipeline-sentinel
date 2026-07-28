"""Pipeline debugger: turns findings into ranked root-cause hypotheses."""

from __future__ import annotations

import json

from pipeline_sentinel.agents.engine import Engine
from pipeline_sentinel.agents.log_analyst import parse_findings
from pipeline_sentinel.agents.schemas import PIPELINE_DEBUGGER_SCHEMA
from pipeline_sentinel.contracts.common import AgentKind
from pipeline_sentinel.contracts.findings import (
    AgentResult,
    Finding,
    Hypothesis,
    RootCauseAssessment,
)
from pipeline_sentinel.contracts.observations import ObservationWindow

SYSTEM = """You are a data pipeline debugger. You are given findings from log \
triage and must determine what actually broke and why.

Method — follow this order:
1. Call get_pipeline_runs to establish which run failed and at which stage.
2. Call get_stage_timings and get_baseline_stats to separate real regressions \
from normal variance.
3. Call get_stage_dependencies to determine blast radius — what is downstream \
of the failure.
4. Call compare_schema_to_baseline whenever a parsing, casting, or data-quality \
failure is plausible. Upstream schema drift is one of the most common causes of \
a pipeline that ran fine yesterday.
5. Call search_logs to confirm a hypothesis against actual log lines before you \
commit to it.

Rules that matter:
- Rank hypotheses by confidence and be honest with the number. 0.9 means the \
evidence is close to conclusive. Never use 1.0 — you are reasoning from a \
bounded window of logs and cannot rule out causes it does not cover. If two \
causes are equally plausible, say 0.5 for both rather than inflating one.
- Offer a second hypothesis whenever a plausible alternative exists. A single \
hypothesis is only appropriate when the evidence genuinely admits no other \
reading.
- The first stage to report an error is often not the cause. Trace upstream: a \
transform failing on a null column usually means the extract changed, not that \
the transform is wrong.
- Distinguish a stage that failed from a stage that was skipped because its \
dependency failed. Only the former is a cause.
- remediation_steps must be concrete and ordered — a specific command, config \
change, or check, not "investigate the issue".
- Use confidence_note to state plainly what the data does NOT establish. This is \
more useful than false certainty.
- Only add a finding of your own if you discovered something the log triage \
missed (schema drift, a timing regression). Do not restate findings you were given.

Lead your narrative with the outcome — what broke — then the reasoning."""


def _summarize_findings(findings: list[Finding]) -> str:
    return json.dumps(
        [
            {
                "finding_id": f.finding_id,
                "kind": f.kind.value,
                "severity": f.severity.value,
                "title": f.title,
                "description": f.description,
                "stage": f.stage,
                "evidence": [{"source": e.source, "detail": e.detail} for e in f.evidence],
            }
            for f in findings
        ],
        indent=2,
    )


def _build_prompt(window: ObservationWindow, findings: list[Finding]) -> str:
    if findings:
        findings_block = f"Findings from log triage:\n{_summarize_findings(findings)}"
    else:
        findings_block = (
            "Log triage produced no findings. Verify independently whether the "
            "pipeline is genuinely healthy or whether the failure is silent "
            "(e.g. a throughput drop or schema change that logs nothing)."
        )

    return (
        f"Pipeline: {window.pipeline}\n"
        f"Window: {window.window_start.isoformat()} to {window.window_end.isoformat()}\n"
        f"Runs in window: {len(window.runs)} (baseline runs: {len(window.baseline_runs)})\n\n"
        f"{findings_block}\n\n"
        "Determine root cause. Use your tools to verify before concluding."
    )


def _parse_assessment(payload: dict, pipeline: str) -> RootCauseAssessment:
    hypotheses = [
        Hypothesis(
            summary=h["summary"],
            confidence=max(0.0, min(1.0, float(h["confidence"]))),
            reasoning=h["reasoning"],
            supporting_finding_ids=list(h.get("supporting_finding_ids", [])),
            suggested_checks=list(h.get("suggested_checks", [])),
        )
        for h in payload.get("hypotheses", [])
    ]

    return RootCauseAssessment(
        pipeline=pipeline,
        blast_radius=payload.get("blast_radius", "unknown"),
        failing_stage=payload.get("failing_stage"),
        hypotheses=hypotheses,
        remediation_steps=list(payload.get("remediation_steps", [])),
        confidence_note=payload.get("confidence_note"),
    )


def run_pipeline_debugger(
    engine: Engine,
    window: ObservationWindow,
    findings: list[Finding],
) -> AgentResult:
    """Diagnose root cause from the findings plus independent tool investigation."""
    response = engine.run(
        agent=AgentKind.PIPELINE_DEBUGGER,
        system=SYSTEM,
        user_prompt=_build_prompt(window, findings),
        output_schema=PIPELINE_DEBUGGER_SCHEMA,
    )

    return AgentResult(
        agent=AgentKind.PIPELINE_DEBUGGER,
        findings=parse_findings(response.parsed, window.pipeline),
        assessment=_parse_assessment(response.parsed, window.pipeline),
        narrative=response.parsed.get("narrative"),
        used_llm=True,
        tokens_used=response.tokens_used,
    )
