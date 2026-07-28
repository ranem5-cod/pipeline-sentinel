"""Command-line entry point."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from pipeline_sentinel.agents.engine import PROVIDERS
from pipeline_sentinel.alerting.sinks import AlertSink, ConsoleSink, WebhookSink
from pipeline_sentinel.constants import DEFAULT_PROVIDER
from pipeline_sentinel.contracts.alerts import AlertPolicy, RoutingRule
from pipeline_sentinel.contracts.common import RunStatus, Severity
from pipeline_sentinel.contracts.run import BudgetLimits, SentinelRequest
from pipeline_sentinel.orchestrator import Sentinel, SentinelReport
from pipeline_sentinel.scenarios.fixtures import SCENARIOS, load_scenario

_EXIT_OK = 0
_EXIT_FINDINGS = 1
_EXIT_ERROR = 2


def _build_sinks(args: argparse.Namespace) -> dict[str, AlertSink]:
    sinks: dict[str, AlertSink] = {"console": ConsoleSink()}
    if args.webhook_url:
        sinks["webhook"] = WebhookSink(url=args.webhook_url, name="webhook")
    return sinks


def _build_policy(args: argparse.Namespace) -> AlertPolicy:
    rules = [
        RoutingRule(
            name="page-on-high",
            min_severity=Severity.HIGH,
            sinks=list(args.sinks or ["console"]),
        ),
        RoutingRule(name="log-everything", min_severity=Severity.LOW, sinks=["console"]),
    ]
    return AlertPolicy(
        dedup_window_seconds=args.dedup_window,
        max_alerts_per_window=args.max_alerts,
        min_dispatch_severity=Severity(args.min_severity),
        routing_rules=rules,
    )


def _print_report(report: SentinelReport) -> None:
    out = sys.stdout
    out.write("\n")
    out.write(f"run      : {report.identity.run_id}\n")
    out.write(f"status   : {report.status.value}\n")
    out.write(f"pipeline : {report.request.pipeline}\n")
    out.write(f"provider : {report.request.provider or '-'}\n")
    out.write(
        f"budget   : {report.budget_usage.llm_calls} llm calls, "
        f"{report.budget_usage.tokens} tokens\n"
    )

    for result in report.agent_results:
        if result.narrative:
            out.write(f"\n[{result.agent.value}]\n{result.narrative}\n")

    if report.findings:
        out.write(f"\nFindings ({len(report.findings)}):\n")
        for f in report.findings:
            out.write(f"  [{f.severity.value:8}] {f.kind.value:22} {f.title}\n")
            for evidence in f.evidence[:1]:
                out.write(f"             evidence: {evidence.source} — {evidence.detail}\n")
    else:
        out.write("\nFindings: none\n")

    if report.assessment:
        a = report.assessment
        out.write(f"\nRoot cause (failing stage: {a.failing_stage or 'unknown'}):\n")
        out.write(f"  blast radius: {a.blast_radius}\n")
        for h in sorted(a.hypotheses, key=lambda x: x.confidence, reverse=True):
            out.write(f"  [{h.confidence:.2f}] {h.summary}\n")
        if a.remediation_steps:
            out.write("  remediation:\n")
            for i, step in enumerate(a.remediation_steps, 1):
                out.write(f"    {i}. {step}\n")
        if a.confidence_note:
            out.write(f"  caveat: {a.confidence_note}\n")

    if report.dispatch:
        d = report.dispatch
        out.write(
            f"\nDispatch: {d.delivered_count()} delivered, {d.failed_count()} failed, "
            f"{d.suppressed_duplicates} deduped, {d.suppressed_rate_limited} throttled, "
            f"{d.suppressed_below_threshold} below threshold\n"
        )

    if report.errors:
        out.write(f"\nErrors ({len(report.errors)}):\n")
        for e in report.errors:
            out.write(f"  [{e.category.value}] {e.code}: {e.message}\n")

    out.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pipeline-sentinel",
        description="Agentic log analysis, pipeline debugging, and alerting.",
    )
    parser.add_argument(
        "--scenario",
        default="schema_drift",
        choices=sorted(SCENARIOS),
        help="Mock scenario to investigate.",
    )
    parser.add_argument("--pipeline", default=None, help="Override the pipeline name.")
    parser.add_argument("--window-minutes", type=int, default=60)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run agents and suppression, but do not actually deliver alerts.",
    )
    parser.add_argument("--webhook-url", default=None, help="Enable the webhook sink.")
    parser.add_argument(
        "--sinks", nargs="*", default=None, help="Sink names for the high-severity route."
    )
    parser.add_argument(
        "--min-severity",
        default="medium",
        choices=[s.value for s in Severity],
        help="Suppress alerts below this severity.",
    )
    parser.add_argument("--dedup-window", type=int, default=3600)
    parser.add_argument("--max-alerts", type=int, default=10)
    parser.add_argument("--max-llm-calls", type=int, default=6)
    parser.add_argument("--max-tokens", type=int, default=120_000)
    parser.add_argument(
        "--provider",
        default=os.environ.get("PIPELINE_SENTINEL_PROVIDER", DEFAULT_PROVIDER),
        choices=sorted(PROVIDERS),
        help=f"Model backend driving the agents (default: {DEFAULT_PROVIDER}).",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("PIPELINE_SENTINEL_MODEL"),
        help="Model id. Defaults to the provider's recommended model.",
    )
    parser.add_argument("--verbose", "-v", action="store_true")

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    window = load_scenario(args.scenario)
    pipeline = args.pipeline or window.pipeline

    request = SentinelRequest(
        pipeline=pipeline,
        window_minutes=args.window_minutes,
        scenario=args.scenario,
        provider=args.provider,
        dry_run=args.dry_run,
    )

    sentinel = Sentinel(
        sinks=_build_sinks(args),
        policy=_build_policy(args),
        limits=BudgetLimits(max_llm_calls=args.max_llm_calls, max_tokens=args.max_tokens),
        model=args.model,
        provider=args.provider,
    )

    report = sentinel.run(request, window)
    _print_report(report)

    if any(
        "insufficient_quota" in e.message or "RESOURCE_EXHAUSTED" in e.message
        for e in report.errors
    ):
        sys.stderr.write(
            "\nThe key authenticated, but the account has no remaining quota.\n"
            "Add billing credit, or try the other backend via --provider.\n\n"
        )
        return _EXIT_ERROR

    if any(
        "credentials" in e.message or e.code == "ENGINE_UNAVAILABLE" for e in report.errors
    ):
        sys.stderr.write(
            "\nThis system needs a model credential to run its agents:\n"
            "  --provider gemini  ->  export GOOGLE_API_KEY=...\n"
            "  --provider openai  ->  export OPENAI_API_KEY=sk-...\n\n"
        )
        return _EXIT_ERROR

    if report.status in (RunStatus.FAILED, RunStatus.BUDGET_EXHAUSTED):
        return _EXIT_ERROR
    if report.findings:
        return _EXIT_FINDINGS
    return _EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
