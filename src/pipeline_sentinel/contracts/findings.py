"""Findings, root-cause hypotheses, and agent results."""

from __future__ import annotations

import hashlib
from datetime import datetime

from pydantic import Field, field_validator

from pipeline_sentinel.contracts.common import (
    AgentKind,
    FindingKind,
    Severity,
    StrictModel,
)


class Evidence(StrictModel):
    """A concrete, quotable pointer back to raw observation data.

    Every finding must carry at least one. This is what stops the LLM from
    asserting things the data does not support.
    """

    source: str
    detail: str
    sample: list[str] = Field(default_factory=list, max_length=5)


class Finding(StrictModel):
    """One observed anomaly. Deterministic detectors and the LLM both emit these."""

    finding_id: str
    kind: FindingKind
    severity: Severity
    title: str
    description: str
    pipeline: str
    stage: str | None = None
    detected_at: datetime
    evidence: list[Evidence] = Field(min_length=1)
    metrics: dict[str, float] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def _title_is_terse(cls, v: str) -> str:
        if len(v) > 120:
            raise ValueError("title must be <= 120 chars")
        return v

    def dedup_key(self) -> str:
        """Stable identity across runs — same anomaly should collapse to one alert."""
        raw = f"{self.pipeline}|{self.stage or '-'}|{self.kind.value}|{self.title}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


class Hypothesis(StrictModel):
    """A candidate root cause, ranked by confidence."""

    summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str
    supporting_finding_ids: list[str] = Field(default_factory=list)
    suggested_checks: list[str] = Field(default_factory=list)


class RootCauseAssessment(StrictModel):
    """The pipeline debugger's synthesized view."""

    pipeline: str
    blast_radius: str
    failing_stage: str | None = None
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    remediation_steps: list[str] = Field(default_factory=list)
    confidence_note: str | None = None

    def top_hypothesis(self) -> Hypothesis | None:
        if not self.hypotheses:
            return None
        return max(self.hypotheses, key=lambda h: h.confidence)


class AgentResult(StrictModel):
    """Uniform envelope for whatever an agent produced."""

    agent: AgentKind
    findings: list[Finding] = Field(default_factory=list)
    assessment: RootCauseAssessment | None = None
    narrative: str | None = None
    used_llm: bool = False
    tokens_used: int = 0
