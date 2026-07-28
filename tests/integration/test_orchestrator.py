"""End-to-end runs against a scripted stub client."""

from __future__ import annotations

import pytest

from pipeline_sentinel.alerting.sinks import CollectingSink
from pipeline_sentinel.contracts.alerts import AlertPolicy
from pipeline_sentinel.contracts.common import RunStatus, Severity
from pipeline_sentinel.contracts.run import BudgetLimits, SentinelRequest
from pipeline_sentinel.orchestrator import Sentinel
from pipeline_sentinel.scenarios.fixtures import healthy, schema_drift
from tests.stub_client import (
    StubClient,
    json_response,
    malformed_tool_arguments_response,
    refusal_response,
    tool_use_response,
)

LOG_PAYLOAD = {
    "narrative": "The transform stage failed three times on an unresolved column and aborted.",
    "findings": [
        {
            "kind": "stage_failure",
            "severity": "critical",
            "title": "Transform aborted after 3 failed attempts",
            "description": "AnalysisException on column amount_usd; run did not complete.",
            "stage": "transform",
            "evidence": [
                {
                    "source": "get_error_signatures",
                    "detail": "3 identical AnalysisExceptions in transform",
                    "sample": ["AnalysisException: cannot resolve 'amount_usd'"],
                }
            ],
        }
    ],
}

DEBUG_PAYLOAD = {
    "narrative": "Upstream renamed amount_usd to order_amount_usd; the transform is not at fault.",
    "blast_radius": "load and publish skipped; no snapshot for downstream consumers",
    "failing_stage": "transform",
    "hypotheses": [
        {
            "summary": "Upstream schema drift renamed amount_usd to order_amount_usd",
            "confidence": 0.92,
            "reasoning": "Schema diff shows the exact rename and the error names both columns.",
            "supporting_finding_ids": ["fnd-0001"],
            "suggested_checks": ["Confirm the upstream release that renamed the column"],
        },
        {
            "summary": "Transform config points at a stale column list",
            "confidence": 0.25,
            "reasoning": "Possible but the schema diff is the simpler explanation.",
            "supporting_finding_ids": [],
            "suggested_checks": ["Diff revenue_rollup_v3 config against last release"],
        },
    ],
    "remediation_steps": [
        "Update revenue_rollup_v3 to read order_amount_usd",
        "Backfill orders_daily for 2026-03-14",
    ],
    "confidence_note": "Does not establish whether the rename was intentional.",
    "findings": [
        {
            "kind": "schema_drift",
            "severity": "high",
            "title": "Column amount_usd renamed to order_amount_usd",
            "description": "orders_raw schema diverged from baseline.",
            "stage": "extract",
            "evidence": [
                {
                    "source": "compare_schema_to_baseline",
                    "detail": "added order_amount_usd, removed amount_usd",
                    "sample": [],
                }
            ],
        }
    ],
}


def alert_payload(dedup_key: str) -> dict:
    return {
        "narrative": "One alert on the root cause; the downstream skips are symptoms.",
        "alerts": [
            {
                "dedup_key": dedup_key,
                "severity": "critical",
                "title": "orders_daily failed: upstream column rename broke transform",
                "summary": (
                    "Upstream renamed amount_usd to order_amount_usd, so transform "
                    "aborted and no snapshot was published. Update revenue_rollup_v3 first."
                ),
                "stage": "transform",
                "finding_ids": ["fnd-0001"],
                "remediation_steps": ["Update revenue_rollup_v3 to read order_amount_usd"],
                "runbook_url": None,
            }
        ],
        "suppressed_rationale": ["load/publish skips are downstream symptoms of the same cause"],
    }


@pytest.fixture
def sink():
    return CollectingSink()


def run_sentinel(client, sink, scenario=schema_drift, **kw):
    sentinel = Sentinel(
        sinks={"collector": sink},
        policy=kw.pop("policy", AlertPolicy(min_dispatch_severity=Severity.LOW)),
        limits=kw.pop("limits", BudgetLimits(max_llm_calls=10)),
        client=client,
        provider=kw.pop("provider", "openai"),
    )
    window = scenario()
    request = SentinelRequest(pipeline=window.pipeline, scenario="test", **kw)
    return sentinel.run(request, window)


def test_full_run_produces_findings_assessment_and_alert(sink):
    # dedup_key must match the first finding's, which the strategist echoes.
    client = StubClient(
        [
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink)

    assert report.status == RunStatus.COMPLETED
    assert len(report.findings) == 2  # one from each analysis agent
    assert report.assessment is not None
    assert report.assessment.top_hypothesis().confidence == 0.92
    assert len(sink.delivered) == 1
    assert not report.errors


def test_agents_are_invoked_in_order_with_scoped_tools(sink):
    client = StubClient(
        [
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    run_sentinel(client, sink)

    calls = client.calls
    assert len(calls) == 3

    # Each agent is offered only its allowlisted tools.
    strategist_tools = {t["function"]["name"] for t in calls[2]["tools"]}
    assert strategist_tools == {"get_recent_alert_history"}

    analyst_tools = {t["function"]["name"] for t in calls[0]["tools"]}
    assert "search_logs" in analyst_tools
    assert "compare_schema_to_baseline" not in analyst_tools


def test_tool_loop_executes_and_feeds_results_back(sink):
    client = StubClient(
        [
            tool_use_response("tu_1", "count_log_levels", {"by_stage": True}),
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink)

    assert report.status == RunStatus.COMPLETED
    # Second call must carry the assistant tool_calls turn plus a tool result.
    second_call_messages = client.calls[1]["messages"]
    assert second_call_messages[-2]["role"] == "assistant"
    assert second_call_messages[-2]["tool_calls"][0]["function"]["name"] == "count_log_levels"
    assert second_call_messages[-1]["role"] == "tool"
    assert second_call_messages[-1]["tool_call_id"] == "tu_1"


def test_disallowed_tool_call_returns_error_result_not_crash(sink):
    client = StubClient(
        [
            # The log analyst asks for a debugger-only tool.
            tool_use_response("tu_1", "compare_schema_to_baseline", {}),
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink)

    assert report.status == RunStatus.COMPLETED
    tool_result = client.calls[1]["messages"][-1]
    assert tool_result["role"] == "tool"
    assert "TOOL_NOT_ALLOWED" in tool_result["content"]


def test_malformed_tool_arguments_do_not_abort_the_run(sink):
    # OpenAI sends tool arguments as a JSON string, which can be malformed.
    client = StubClient(
        [
            malformed_tool_arguments_response("tu_1", "count_log_levels"),
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink)

    assert report.status == RunStatus.COMPLETED
    # The model is told the arguments were unparseable rather than the run dying.
    tool_msg = client.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool"
    assert "not valid JSON" in tool_msg["content"]


def test_healthy_scenario_alerts_on_nothing(sink):
    empty = {"narrative": "No anomalies in this window.", "findings": []}
    clean_assessment = {
        "narrative": "Pipeline is healthy.",
        "blast_radius": "none",
        "failing_stage": None,
        "hypotheses": [],
        "remediation_steps": [],
        "confidence_note": None,
        "findings": [],
    }
    client = StubClient([json_response(empty), json_response(clean_assessment)])

    report = run_sentinel(client, sink, scenario=healthy)

    assert report.status == RunStatus.COMPLETED
    assert report.findings == []
    assert len(sink.delivered) == 0
    # The alert agent must never have been called — nothing to alert on.
    assert len(client.calls) == 2


def test_refusal_degrades_run_instead_of_crashing(sink):
    client = StubClient(
        [refusal_response(), json_response(DEBUG_PAYLOAD), json_response(alert_payload("k1"))]
    )
    report = run_sentinel(client, sink)

    assert report.status == RunStatus.DEGRADED
    assert any(e.code == "LOG_ANALYSIS_FAILED" for e in report.errors)
    # The debugger still ran and produced a diagnosis.
    assert report.assessment is not None


def test_missing_credentials_abort_run_without_retrying_each_agent(sink):
    import httpx
    import openai

    calls: list = []

    def _auth_error() -> openai.AuthenticationError:
        # AuthenticationError reads status off a real response object.
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        response = httpx.Response(401, request=request, json={"error": {"message": "bad key"}})
        return openai.AuthenticationError(
            "Incorrect API key provided", response=response, body=None
        )

    class _Completions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            raise _auth_error()

    class _Chat:
        completions = _Completions()

    class NoCredsClient:
        chat = _Chat()

    report = run_sentinel(NoCredsClient(), sink)

    assert report.status == RunStatus.FAILED
    # Exactly one attempt — the debugger and strategist must not re-try.
    assert len(calls) == 1
    assert any(e.code == "ENGINE_UNAVAILABLE" for e in report.errors)
    assert len(report.errors) == 1


def test_insufficient_quota_aborts_run_without_retrying_each_agent(sink):
    import httpx
    import openai

    calls: list = []

    class _Completions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
            response = httpx.Response(
                429,
                request=request,
                json={"error": {"message": "quota", "code": "insufficient_quota"}},
            )
            raise openai.RateLimitError(
                "You exceeded your current quota",
                response=response,
                body={"code": "insufficient_quota"},
            )

    class _Chat:
        completions = _Completions()

    class NoQuotaClient:
        chat = _Chat()

    report = run_sentinel(NoQuotaClient(), sink)

    assert report.status == RunStatus.FAILED
    # A permanent 429 must not be retried by the debugger and strategist.
    assert len(calls) == 1
    assert len(report.errors) == 1


def test_budget_exhaustion_stops_the_run(sink):
    client = StubClient([json_response(LOG_PAYLOAD), json_response(DEBUG_PAYLOAD)])
    report = run_sentinel(client, sink, limits=BudgetLimits(max_llm_calls=1))

    assert report.status == RunStatus.BUDGET_EXHAUSTED
    assert any(e.code == "BUDGET_EXHAUSTED" for e in report.errors)
    assert len(sink.delivered) == 0


def test_dry_run_suppresses_actual_delivery(sink):
    client = StubClient(
        [
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink, dry_run=True)

    assert report.status == RunStatus.COMPLETED
    assert report.dispatch.delivered_count() == 1
    assert len(sink.delivered) == 0


def test_audit_trail_records_every_stage(sink):
    client = StubClient(
        [
            json_response(LOG_PAYLOAD),
            json_response(DEBUG_PAYLOAD),
            json_response(alert_payload("k1")),
        ]
    )
    report = run_sentinel(client, sink)

    actions = {(e.component, e.action) for e in report.audit_events}
    assert ("orchestrator", "run_started") in actions
    assert ("log_analyst", "completed") in actions
    assert ("pipeline_debugger", "completed") in actions
    assert ("dispatcher", "completed") in actions
    assert ("orchestrator", "run_finished") in actions
