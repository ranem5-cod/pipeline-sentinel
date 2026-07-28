"""Alert dedup, routing, and delivery."""

from pipeline_sentinel.alerting.dispatcher import AlertDispatcher
from pipeline_sentinel.alerting.sinks import (
    AlertSink,
    CollectingSink,
    ConsoleSink,
    WebhookSink,
)

__all__ = [
    "AlertDispatcher",
    "AlertSink",
    "CollectingSink",
    "ConsoleSink",
    "WebhookSink",
]
