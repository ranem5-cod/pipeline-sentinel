"""Alert dispatch: dedup -> severity threshold -> rate limit -> route -> deliver.

Order matters. Duplicates are suppressed before they consume rate-limit budget,
so a single flapping alert cannot starve genuinely new alerts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from pipeline_sentinel.alerting.sinks import AlertSink
from pipeline_sentinel.contracts.alerts import (
    Alert,
    AlertPolicy,
    DeliveryReceipt,
    DispatchSummary,
)
from pipeline_sentinel.contracts.common import SEVERITY_ORDER, DeliveryStatus, SinkKind
from pipeline_sentinel.runtime.clock import get_clock

log = logging.getLogger(__name__)


class AlertDispatcher:
    def __init__(
        self,
        policy: AlertPolicy,
        sinks: dict[str, AlertSink],
        dry_run: bool = False,
    ) -> None:
        self._policy = policy
        self._sinks = sinks
        self._dry_run = dry_run
        self._last_sent: dict[str, datetime] = {}
        self._window_started: datetime | None = None
        self._window_count = 0

    def _is_duplicate(self, alert: Alert, now: datetime) -> bool:
        previous = self._last_sent.get(alert.dedup_key)
        if previous is None:
            return False
        window = timedelta(seconds=self._policy.dedup_window_seconds)
        return now - previous < window

    def _is_rate_limited(self, now: datetime) -> bool:
        window = timedelta(seconds=self._policy.rate_limit_window_seconds)
        if self._window_started is None or now - self._window_started >= window:
            self._window_started = now
            self._window_count = 0
            return False
        return self._window_count >= self._policy.max_alerts_per_window

    def _sinks_for(self, alert: Alert) -> list[AlertSink]:
        """Resolve routing rules to sink instances, preserving order and deduping."""
        if not self._policy.routing_rules:
            return list(self._sinks.values())

        selected: list[AlertSink] = []
        seen: set[str] = set()
        for rule in self._policy.routing_rules:
            if not rule.matches(alert, SEVERITY_ORDER):
                continue
            for sink_name in rule.sinks:
                sink = self._sinks.get(sink_name)
                if sink is None:
                    log.warning("routing rule %s references unknown sink %s", rule.name, sink_name)
                    continue
                if sink.name in seen:
                    continue
                seen.add(sink.name)
                selected.append(sink)
        return selected

    def dispatch(self, alerts: list[Alert]) -> DispatchSummary:
        """Run the full suppression and delivery pipeline."""
        now = get_clock().now()
        summary = DispatchSummary()

        # Most severe first, so rate-limit budget goes to what matters.
        ordered = sorted(alerts, key=lambda a: SEVERITY_ORDER[a.severity], reverse=True)

        for alert in ordered:
            if SEVERITY_ORDER[alert.severity] < SEVERITY_ORDER[self._policy.min_dispatch_severity]:
                summary.suppressed_below_threshold += 1
                continue

            if self._is_duplicate(alert, now):
                summary.suppressed_duplicates += 1
                summary.receipts.append(
                    DeliveryReceipt(
                        alert_id=alert.alert_id,
                        sink="-",
                        sink_kind=SinkKind.CONSOLE,
                        status=DeliveryStatus.SUPPRESSED_DUPLICATE,
                        attempted_at=now,
                        detail=f"within {self._policy.dedup_window_seconds}s dedup window",
                    )
                )
                continue

            if self._is_rate_limited(now):
                summary.suppressed_rate_limited += 1
                continue

            targets = self._sinks_for(alert)
            if not targets:
                log.warning("alert %s matched no sink", alert.alert_id)
                continue

            summary.alerts.append(alert)
            self._last_sent[alert.dedup_key] = now
            self._window_count += 1

            for sink in targets:
                summary.receipts.append(self._deliver(sink, alert, now))

        return summary

    def _deliver(self, sink: AlertSink, alert: Alert, now: datetime) -> DeliveryReceipt:
        if self._dry_run:
            return DeliveryReceipt(
                alert_id=alert.alert_id,
                sink=sink.name,
                sink_kind=sink.kind,
                status=DeliveryStatus.DELIVERED,
                attempted_at=now,
                detail="dry run — not actually sent",
            )

        try:
            sink.deliver(alert)
        except Exception as exc:  # noqa: BLE001 — a failed sink must not abort the rest
            log.warning("sink %s failed for alert %s: %s", sink.name, alert.alert_id, exc)
            return DeliveryReceipt(
                alert_id=alert.alert_id,
                sink=sink.name,
                sink_kind=sink.kind,
                status=DeliveryStatus.FAILED,
                attempted_at=now,
                detail=str(exc),
            )

        return DeliveryReceipt(
            alert_id=alert.alert_id,
            sink=sink.name,
            sink_kind=sink.kind,
            status=DeliveryStatus.DELIVERED,
            attempted_at=now,
        )
