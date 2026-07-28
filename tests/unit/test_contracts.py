"""Contract validation and invariants."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pipeline_sentinel.contracts.common import SEVERITY_ORDER, Severity
from pipeline_sentinel.contracts.findings import Evidence, Finding, Hypothesis
from pipeline_sentinel.contracts.run import BudgetLimits, BudgetUsage
from pipeline_sentinel.runtime.clock import get_clock


def make_finding(**kw) -> Finding:
    defaults = {
        "finding_id": "fnd-0001",
        "kind": "stage_failure",
        "severity": "high",
        "title": "Transform failed",
        "description": "Transform aborted after 3 attempts.",
        "pipeline": "orders_daily",
        "stage": "transform",
        "detected_at": get_clock().now(),
        "evidence": [Evidence(source="search_logs", detail="3 AnalysisExceptions")],
    }
    return Finding(**{**defaults, **kw})


def test_finding_requires_evidence():
    with pytest.raises(ValidationError):
        make_finding(evidence=[])


def test_finding_rejects_overlong_title():
    with pytest.raises(ValidationError):
        make_finding(title="x" * 121)


def test_extra_fields_are_forbidden():
    with pytest.raises(ValidationError):
        make_finding(unexpected_field="boom")


def test_dedup_key_is_stable_across_instances():
    a = make_finding(finding_id="fnd-0001")
    b = make_finding(finding_id="fnd-9999")
    # Different IDs, same underlying anomaly — must collapse.
    assert a.dedup_key() == b.dedup_key()


def test_dedup_key_differs_across_stages():
    a = make_finding(stage="transform")
    b = make_finding(stage="load")
    assert a.dedup_key() != b.dedup_key()


def test_evidence_sample_is_capped():
    with pytest.raises(ValidationError):
        Evidence(source="search_logs", detail="too many", sample=[str(i) for i in range(6)])


def test_hypothesis_confidence_is_bounded():
    with pytest.raises(ValidationError):
        Hypothesis(summary="s", confidence=1.4, reasoning="r")


def test_severity_ordering_is_monotonic():
    order = [Severity.INFO, Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
    values = [SEVERITY_ORDER[s] for s in order]
    assert values == sorted(values)


def test_budget_usage_detects_overrun():
    limits = BudgetLimits(max_llm_calls=3, max_tokens=1000, max_alerts=5)
    assert not BudgetUsage(llm_calls=3, tokens=1000, alerts=5).exceeds(limits)
    assert BudgetUsage(llm_calls=4).exceeds(limits)
    assert BudgetUsage(tokens=1001).exceeds(limits)
