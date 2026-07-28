"""Alert sinks. Console and generic webhook ship working."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Protocol

from pipeline_sentinel.contracts.alerts import Alert
from pipeline_sentinel.contracts.common import SinkKind

log = logging.getLogger(__name__)

_SEVERITY_MARKER = {
    "critical": "!!!",
    "high": "!!",
    "medium": "!",
    "low": "-",
    "info": " ",
}


class AlertSink(Protocol):
    name: str
    kind: SinkKind

    def deliver(self, alert: Alert) -> None:
        """Deliver one alert. Raise on failure — the dispatcher records the receipt."""
        ...


class ConsoleSink:
    """Human-readable stdout output. Default sink; needs no configuration."""

    kind = SinkKind.CONSOLE

    def __init__(self, name: str = "console", stream=None) -> None:
        self.name = name
        self._stream = stream

    def deliver(self, alert: Alert) -> None:
        import sys

        stream = self._stream or sys.stdout
        marker = _SEVERITY_MARKER.get(alert.severity.value, " ")

        lines = [
            "",
            "=" * 72,
            f"[{marker}] {alert.severity.value.upper()}  {alert.title}",
            "=" * 72,
            f"pipeline : {alert.pipeline}",
            f"stage    : {alert.stage or '-'}",
            f"alert_id : {alert.alert_id}  (dedup {alert.dedup_key})",
            f"time     : {alert.created_at.isoformat()}",
            "",
            alert.summary,
        ]

        if alert.remediation_steps:
            lines.append("")
            lines.append("Remediation:")
            lines.extend(f"  {i}. {step}" for i, step in enumerate(alert.remediation_steps, 1))

        if alert.runbook_url:
            lines.append("")
            lines.append(f"Runbook: {alert.runbook_url}")

        lines.append("=" * 72)
        stream.write("\n".join(lines) + "\n")
        if hasattr(stream, "flush"):
            stream.flush()


class WebhookSink:
    """POSTs the alert as JSON. Works with any endpoint that accepts a JSON body."""

    kind = SinkKind.WEBHOOK

    def __init__(
        self,
        url: str,
        name: str = "webhook",
        timeout_seconds: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self._url = url
        self._timeout = timeout_seconds
        self._headers = {"Content-Type": "application/json", **(headers or {})}

    def deliver(self, alert: Alert) -> None:
        payload = json.dumps(
            {
                "alert_id": alert.alert_id,
                "dedup_key": alert.dedup_key,
                "severity": alert.severity.value,
                "title": alert.title,
                "summary": alert.summary,
                "pipeline": alert.pipeline,
                "stage": alert.stage,
                "created_at": alert.created_at.isoformat(),
                "finding_ids": alert.finding_ids,
                "remediation_steps": alert.remediation_steps,
                "runbook_url": alert.runbook_url,
                "annotations": alert.annotations,
            }
        ).encode()

        request = urllib.request.Request(  # noqa: S310 — URL is operator-configured
            self._url, data=payload, headers=self._headers, method="POST"
        )

        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                if response.status >= 400:
                    raise RuntimeError(f"webhook returned HTTP {response.status}")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"webhook returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"webhook unreachable: {exc.reason}") from exc


class CollectingSink:
    """Captures alerts in memory. For tests and --dry-run."""

    kind = SinkKind.CONSOLE

    def __init__(self, name: str = "collector") -> None:
        self.name = name
        self.delivered: list[Alert] = []

    def deliver(self, alert: Alert) -> None:
        self.delivered.append(alert)
