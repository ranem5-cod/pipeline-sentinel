"""Alert strategist: decides what is worth paging a human about."""

from __future__ import annotations

import json

from pipeline_sentinel.agents.engine import Engine
from pipeline_sentinel.agents.schemas import ALERT_STRATEGIST_SCHEMA
from pipeline_sentinel.contracts.alerts import Alert
from pipeline_sentinel.contracts.common import AgentKind, Severity
from pipeline_sentinel.contracts.findings import AgentResult, Finding, RootCauseAssessment
from pipeline_sentinel.runtime.clock import get_clock
from pipeline_sentinel.runtime.ids import generate_alert_id

SYSTEM = """You decide which pipeline problems are worth waking someone up for.

Call get_recent_alert_history first so you do not duplicate a page that already \
went out.

Rules that matter:
- Alert on causes, not symptoms. If eight stages failed because one upstream \
extract broke, that is ONE alert about the extract — not eight.
- An alert must tell the responder three things in its summary: what happened, \
what is affected, and what to do first. A title alone is not actionable.
- Severity is about consequence, not volume. Silent data corruption reaching a \
production table outranks a noisy retry loop that self-healed.
- Reuse the dedup_key of the finding the alert is built from, verbatim. The \
dispatcher uses it to collapse repeats across runs.
- Be willing to suppress. Findings that are informational, already-alerted, or \
self-resolved belong in suppressed_rationale with a one-line reason, not in \
alerts. Over-alerting is how on-call rotations learn to ignore alerts.
- Set remediation_steps from the debugger's assessment where one exists. Do not \
invent remediation the debugger did not support."""

_SEVERITY_TO_ENUM = {s.value: s for s in Severity}


def _build_prompt(
    pipeline: str,
    findings: list[Finding],
    assessment: RootCauseAssessment | None,
) -> str:
    findings_block = json.dumps(
        [
            {
                "finding_id": f.finding_id,
                "dedup_key": f.dedup_key(),
                "kind": f.kind.value,
                "severity": f.severity.value,
                "title": f.title,
                "description": f.description,
                "stage": f.stage,
            }
            for f in findings
        ],
        indent=2,
    )

    if assessment is not None:
        top = assessment.top_hypothesis()
        assessment_block = json.dumps(
            {
                "failing_stage": assessment.failing_stage,
                "blast_radius": assessment.blast_radius,
                "top_hypothesis": (
                    {"summary": top.summary, "confidence": top.confidence} if top else None
                ),
                "remediation_steps": assessment.remediation_steps,
                "confidence_note": assessment.confidence_note,
            },
            indent=2,
        )
    else:
        assessment_block = "No root-cause assessment was produced."

    return (
        f"Pipeline: {pipeline}\n\n"
        f"Findings:\n{findings_block}\n\n"
        f"Root-cause assessment:\n{assessment_block}\n\n"
        "Decide what to alert on. Suppress anything that would not justify "
        "interrupting an on-call engineer."
    )


def _parse_alerts(payload: dict, pipeline: str) -> list[Alert]:
    now = get_clock().now()
    return [
        Alert(
            alert_id=generate_alert_id(),
            dedup_key=raw["dedup_key"],
            severity=_SEVERITY_TO_ENUM[raw["severity"]],
            title=raw["title"][:120],
            summary=raw["summary"],
            pipeline=pipeline,
            stage=raw.get("stage"),
            created_at=now,
            finding_ids=list(raw.get("finding_ids", [])),
            remediation_steps=list(raw.get("remediation_steps", [])),
            runbook_url=raw.get("runbook_url"),
        )
        for raw in payload.get("alerts", [])
    ]


def run_alert_strategist(
    engine: Engine,
    pipeline: str,
    findings: list[Finding],
    assessment: RootCauseAssessment | None,
) -> tuple[AgentResult, list[Alert]]:
    """Decide which findings warrant an alert. Returns the result and proposed alerts."""
    response = engine.run(
        agent=AgentKind.ALERT_STRATEGIST,
        system=SYSTEM,
        user_prompt=_build_prompt(pipeline, findings, assessment),
        output_schema=ALERT_STRATEGIST_SCHEMA,
    )

    alerts = _parse_alerts(response.parsed, pipeline)
    result = AgentResult(
        agent=AgentKind.ALERT_STRATEGIST,
        narrative=response.parsed.get("narrative"),
        used_llm=True,
        tokens_used=response.tokens_used,
    )
    return result, alerts
