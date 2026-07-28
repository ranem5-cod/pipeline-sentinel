"""Dedup, rate limiting, severity threshold, and routing."""

from __future__ import annotations

import pytest

from pipeline_sentinel.alerting.dispatcher import AlertDispatcher
from pipeline_sentinel.alerting.sinks import CollectingSink
from pipeline_sentinel.contracts.alerts import Alert, AlertPolicy, RoutingRule
from pipeline_sentinel.contracts.common import DeliveryStatus, Severity
from pipeline_sentinel.runtime.clock import get_clock
from pipeline_sentinel.runtime.ids import generate_alert_id


def make_alert(severity: Severity = Severity.HIGH, dedup_key: str = "abc123", **kw) -> Alert:
    return Alert(
        alert_id=generate_alert_id(),
        dedup_key=dedup_key,
        severity=severity,
        title=kw.get("title", "Transform stage failed"),
        summary="The transform stage failed three times and aborted the run.",
        pipeline=kw.get("pipeline", "orders_daily"),
        stage="transform",
        created_at=get_clock().now(),
    )


@pytest.fixture
def sink():
    return CollectingSink()


def test_alert_is_delivered(sink):
    dispatcher = AlertDispatcher(AlertPolicy(), {"collector": sink})
    summary = dispatcher.dispatch([make_alert()])
    assert summary.delivered_count() == 1
    assert len(sink.delivered) == 1


def test_duplicate_within_window_is_suppressed(sink):
    dispatcher = AlertDispatcher(AlertPolicy(dedup_window_seconds=3600), {"collector": sink})
    dispatcher.dispatch([make_alert(dedup_key="same")])
    summary = dispatcher.dispatch([make_alert(dedup_key="same")])

    assert summary.suppressed_duplicates == 1
    assert len(sink.delivered) == 1
    assert summary.receipts[0].status == DeliveryStatus.SUPPRESSED_DUPLICATE


def test_duplicate_after_window_is_delivered_again(sink, fixed_clock):
    dispatcher = AlertDispatcher(AlertPolicy(dedup_window_seconds=60), {"collector": sink})
    dispatcher.dispatch([make_alert(dedup_key="same")])
    fixed_clock.advance(120)
    dispatcher.dispatch([make_alert(dedup_key="same")])

    assert len(sink.delivered) == 2


def test_distinct_dedup_keys_both_deliver(sink):
    dispatcher = AlertDispatcher(AlertPolicy(), {"collector": sink})
    summary = dispatcher.dispatch([make_alert(dedup_key="a"), make_alert(dedup_key="b")])
    assert summary.delivered_count() == 2


def test_rate_limit_caps_alerts_per_window(sink):
    policy = AlertPolicy(max_alerts_per_window=2, rate_limit_window_seconds=3600)
    dispatcher = AlertDispatcher(policy, {"collector": sink})

    summary = dispatcher.dispatch([make_alert(dedup_key=f"k{i}") for i in range(5)])

    assert len(sink.delivered) == 2
    assert summary.suppressed_rate_limited == 3


def test_rate_limit_budget_goes_to_most_severe_first(sink):
    policy = AlertPolicy(
        max_alerts_per_window=1,
        min_dispatch_severity=Severity.LOW,
    )
    dispatcher = AlertDispatcher(policy, {"collector": sink})

    dispatcher.dispatch(
        [
            make_alert(severity=Severity.LOW, dedup_key="low"),
            make_alert(severity=Severity.CRITICAL, dedup_key="crit"),
        ]
    )

    assert len(sink.delivered) == 1
    assert sink.delivered[0].severity == Severity.CRITICAL


def test_below_threshold_alerts_are_suppressed(sink):
    policy = AlertPolicy(min_dispatch_severity=Severity.HIGH)
    dispatcher = AlertDispatcher(policy, {"collector": sink})

    summary = dispatcher.dispatch(
        [
            make_alert(severity=Severity.LOW, dedup_key="a"),
            make_alert(severity=Severity.HIGH, dedup_key="b"),
        ]
    )

    assert summary.suppressed_below_threshold == 1
    assert len(sink.delivered) == 1


def test_routing_sends_high_severity_to_pager_only(fixed_clock):
    pager = CollectingSink(name="pager")
    chat = CollectingSink(name="chat")
    policy = AlertPolicy(
        min_dispatch_severity=Severity.LOW,
        routing_rules=[
            RoutingRule(name="page", min_severity=Severity.CRITICAL, sinks=["pager"]),
            RoutingRule(name="chat", min_severity=Severity.LOW, sinks=["chat"]),
        ],
    )
    dispatcher = AlertDispatcher(policy, {"pager": pager, "chat": chat})

    dispatcher.dispatch(
        [
            make_alert(severity=Severity.MEDIUM, dedup_key="m"),
            make_alert(severity=Severity.CRITICAL, dedup_key="c"),
        ]
    )

    assert [a.severity for a in pager.delivered] == [Severity.CRITICAL]
    assert len(chat.delivered) == 2  # chat rule matches both


def test_routing_filters_by_pipeline(sink):
    policy = AlertPolicy(
        min_dispatch_severity=Severity.LOW,
        routing_rules=[
            RoutingRule(
                name="orders-only",
                min_severity=Severity.LOW,
                sinks=["collector"],
                pipelines=["orders_daily"],
            )
        ],
    )
    dispatcher = AlertDispatcher(policy, {"collector": sink})

    dispatcher.dispatch(
        [
            make_alert(dedup_key="a", pipeline="orders_daily"),
            make_alert(dedup_key="b", pipeline="clicks_hourly"),
        ]
    )

    assert len(sink.delivered) == 1
    assert sink.delivered[0].pipeline == "orders_daily"


def test_failing_sink_does_not_block_other_sinks():
    class ExplodingSink:
        name = "broken"
        kind = CollectingSink().kind

        def deliver(self, alert):
            raise RuntimeError("connection refused")

    good = CollectingSink(name="good")
    dispatcher = AlertDispatcher(AlertPolicy(), {"broken": ExplodingSink(), "good": good})

    summary = dispatcher.dispatch([make_alert()])

    assert summary.failed_count() == 1
    assert len(good.delivered) == 1


def test_dry_run_does_not_deliver(sink):
    dispatcher = AlertDispatcher(AlertPolicy(), {"collector": sink}, dry_run=True)
    summary = dispatcher.dispatch([make_alert()])

    assert summary.delivered_count() == 1  # receipt says delivered...
    assert len(sink.delivered) == 0  # ...but nothing actually went out
