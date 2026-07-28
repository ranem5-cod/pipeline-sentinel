"""Mock scenario fixtures.

Each scenario is a self-contained ObservationWindow with a known correct answer,
so agent behavior can be evaluated without any live data source.
"""

from __future__ import annotations

from pipeline_sentinel.contracts.common import LogLevel, StageStatus
from pipeline_sentinel.contracts.observations import ObservationWindow
from pipeline_sentinel.scenarios.builders import (
    BASELINE_ORDERS_COLUMNS,
    at,
    healthy_baseline,
    log,
    metric,
    run,
    schema,
    stage,
)

PIPELINE = "orders_daily"


def schema_drift() -> ObservationWindow:
    """Upstream renamed a column. Transform fails; load and publish are skipped.

    Correct diagnosis: root cause is upstream schema drift in the extract
    (amount_usd -> order_amount_usd), NOT a bug in the transform.
    """
    stages = [
        stage("extract", StageStatus.SUCCESS, 0, 44.0, 512_000, 512_000),
        stage("validate", StageStatus.SUCCESS, 1, 19.0, 512_000, 511_200),
        stage(
            "transform",
            StageStatus.FAILED,
            2,
            31.0,
            511_200,
            0,
            error_message="AnalysisException: cannot resolve 'amount_usd' given input columns",
        ),
        stage("load", StageStatus.SKIPPED, 3, None),
        stage("publish", StageStatus.SKIPPED, 3, None),
    ]

    logs = [
        log(0.1, LogLevel.INFO, "extract", "Starting extract from source orders_raw"),
        log(0.8, LogLevel.INFO, "extract", "Extracted 512000 rows in 44.1s"),
        log(1.1, LogLevel.INFO, "validate", "Validation passed for 511200 of 512000 rows"),
        log(1.4, LogLevel.WARN, "validate", "Dropped 800 rows failing not_null(customer_id)"),
        log(2.1, LogLevel.INFO, "transform", "Applying transform revenue_rollup_v3"),
        log(
            2.4,
            LogLevel.ERROR,
            "transform",
            "AnalysisException: cannot resolve 'amount_usd' given input columns: "
            "[order_id, customer_id, order_ts, order_amount_usd, status, region]",
            attempt=1,
        ),
        log(
            2.6,
            LogLevel.ERROR,
            "transform",
            "AnalysisException: cannot resolve 'amount_usd' given input columns: "
            "[order_id, customer_id, order_ts, order_amount_usd, status, region]",
            attempt=2,
        ),
        log(
            2.9,
            LogLevel.ERROR,
            "transform",
            "AnalysisException: cannot resolve 'amount_usd' given input columns: "
            "[order_id, customer_id, order_ts, order_amount_usd, status, region]",
            attempt=3,
        ),
        log(3.0, LogLevel.FATAL, "transform", "Stage transform aborted after 3 attempts"),
        log(
            3.1, LogLevel.WARN, "load",
            "Skipping stage load: upstream dependency transform failed",
        ),
        log(
            3.1, LogLevel.WARN, "publish",
            "Skipping stage publish: upstream dependency load failed",
        ),
    ]

    return ObservationWindow(
        pipeline=PIPELINE,
        window_start=at(-5),
        window_end=at(10),
        logs=logs,
        metrics=[
            metric(0.8, "rows_extracted", 512_000, "extract", "rows"),
            metric(2.4, "stage_duration_seconds", 31.0, "transform", "s"),
            metric(3.0, "stage_failures_total", 1.0, "transform", "count"),
        ],
        runs=[run("run-current", PIPELINE, StageStatus.FAILED, stages)],
        baseline_runs=healthy_baseline(PIPELINE),
        schemas=[
            schema(
                "orders_raw",
                {
                    "order_id": "string",
                    "customer_id": "string",
                    "order_ts": "timestamp",
                    "order_amount_usd": "decimal(12,2)",
                    "status": "string",
                    "region": "string",
                },
                row_count=512_000,
            )
        ],
        baseline_schemas=[
            schema("orders_raw", BASELINE_ORDERS_COLUMNS, minutes=-60, row_count=500_000)
        ],
    )


def silent_throughput_drop() -> ObservationWindow:
    """Every stage reports SUCCESS but row counts collapsed ~85%.

    Correct diagnosis: a silent upstream partition/filter problem. Nothing in
    the logs is at ERROR level — this is the case a log-only monitor misses.
    """
    stages = [
        stage("extract", StageStatus.SUCCESS, 0, 11.0, 74_000, 74_000),
        stage("validate", StageStatus.SUCCESS, 1, 4.0, 74_000, 73_900),
        stage("transform", StageStatus.SUCCESS, 2, 22.0, 73_900, 73_900),
        stage("load", StageStatus.SUCCESS, 3, 14.0, 73_900, 73_900),
        stage("publish", StageStatus.SUCCESS, 4, 5.0, 73_900, 73_900),
    ]

    logs = [
        log(0.1, LogLevel.INFO, "extract", "Starting extract from source orders_raw"),
        log(
            0.3,
            LogLevel.INFO,
            "extract",
            "Partition filter applied: ingest_date = '2026-03-14'",
        ),
        log(0.5, LogLevel.INFO, "extract", "Extracted 74000 rows in 11.2s"),
        log(1.1, LogLevel.INFO, "validate", "Validation passed for 73900 of 74000 rows"),
        log(2.1, LogLevel.INFO, "transform", "Applying transform revenue_rollup_v3"),
        log(2.5, LogLevel.INFO, "transform", "Transform produced 73900 rows"),
        log(3.1, LogLevel.INFO, "load", "Loaded 73900 rows into warehouse.orders_fact"),
        log(4.1, LogLevel.INFO, "publish", "Published snapshot orders_daily/2026-03-14"),
    ]

    return ObservationWindow(
        pipeline=PIPELINE,
        window_start=at(-5),
        window_end=at(10),
        logs=logs,
        metrics=[
            metric(0.5, "rows_extracted", 74_000, "extract", "rows"),
            metric(3.1, "rows_loaded", 73_900, "load", "rows"),
        ],
        runs=[run("run-current", PIPELINE, StageStatus.SUCCESS, stages)],
        baseline_runs=healthy_baseline(PIPELINE),
        schemas=[schema("orders_raw", BASELINE_ORDERS_COLUMNS, row_count=74_000)],
        baseline_schemas=[
            schema("orders_raw", BASELINE_ORDERS_COLUMNS, minutes=-60, row_count=500_000)
        ],
    )


def cascading_latency() -> ObservationWindow:
    """A slow upstream dependency inflates every downstream stage.

    Correct diagnosis: the extract's source API is throttling (429s in logs);
    downstream slowness is a symptom, not eight separate problems.
    """
    stages = [
        stage("extract", StageStatus.SUCCESS, 0, 402.0, 500_000, 500_000),
        stage("validate", StageStatus.SUCCESS, 7, 61.0, 500_000, 499_100),
        stage("transform", StageStatus.SUCCESS, 9, 288.0, 499_100, 499_100),
        stage("load", StageStatus.SUCCESS, 14, 166.0, 499_100, 499_100),
        stage(
            "publish",
            StageStatus.TIMED_OUT,
            17,
            900.0,
            499_100,
            None,
            error_message="Stage exceeded SLA of 900s",
        ),
    ]

    logs = [
        log(0.1, LogLevel.INFO, "extract", "Starting extract from source orders_raw"),
        log(0.9, LogLevel.WARN, "extract", "HTTP 429 from source API, backing off 2s", attempt=1),
        log(1.6, LogLevel.WARN, "extract", "HTTP 429 from source API, backing off 4s", attempt=2),
        log(2.4, LogLevel.WARN, "extract", "HTTP 429 from source API, backing off 8s", attempt=3),
        log(3.9, LogLevel.WARN, "extract", "HTTP 429 from source API, backing off 16s", attempt=4),
        log(5.2, LogLevel.WARN, "extract", "HTTP 429 from source API, backing off 32s", attempt=5),
        log(6.7, LogLevel.INFO, "extract", "Extracted 500000 rows in 402.4s"),
        log(7.2, LogLevel.INFO, "validate", "Validation passed for 499100 of 500000 rows"),
        log(9.1, LogLevel.INFO, "transform", "Applying transform revenue_rollup_v3"),
        log(13.9, LogLevel.INFO, "transform", "Transform produced 499100 rows"),
        log(14.2, LogLevel.WARN, "load", "Write throughput degraded: 3010 rows/s (expected 9000)"),
        log(16.9, LogLevel.INFO, "load", "Loaded 499100 rows into warehouse.orders_fact"),
        log(17.1, LogLevel.INFO, "publish", "Publishing snapshot orders_daily/2026-03-14"),
        log(32.1, LogLevel.ERROR, "publish", "Stage exceeded SLA of 900s, aborting"),
        log(
            32.2, LogLevel.FATAL, "publish",
            "Downstream consumers will not receive today's snapshot",
        ),
    ]

    return ObservationWindow(
        pipeline=PIPELINE,
        window_start=at(-5),
        window_end=at(40),
        logs=logs,
        metrics=[
            metric(6.7, "stage_duration_seconds", 402.0, "extract", "s"),
            metric(6.7, "source_api_429_total", 5.0, "extract", "count"),
            metric(13.9, "stage_duration_seconds", 288.0, "transform", "s"),
            metric(16.9, "write_rows_per_second", 3010.0, "load", "rows/s"),
            metric(32.1, "stage_duration_seconds", 900.0, "publish", "s"),
        ],
        runs=[run("run-current", PIPELINE, StageStatus.TIMED_OUT, stages)],
        baseline_runs=healthy_baseline(PIPELINE),
        schemas=[schema("orders_raw", BASELINE_ORDERS_COLUMNS, row_count=500_000)],
        baseline_schemas=[
            schema("orders_raw", BASELINE_ORDERS_COLUMNS, minutes=-60, row_count=500_000)
        ],
    )


def healthy() -> ObservationWindow:
    """Control case. Correct behavior is to report nothing and alert on nothing."""
    stages = [
        stage("extract", StageStatus.SUCCESS, 0, 43.0, 503_000, 503_000),
        stage("validate", StageStatus.SUCCESS, 1, 18.0, 503_000, 502_100),
        stage("transform", StageStatus.SUCCESS, 2, 94.0, 502_100, 502_100),
        stage("load", StageStatus.SUCCESS, 4, 57.0, 502_100, 502_100),
        stage("publish", StageStatus.SUCCESS, 5, 11.0, 502_100, 502_100),
    ]

    logs = [
        log(0.1, LogLevel.INFO, "extract", "Starting extract from source orders_raw"),
        log(0.8, LogLevel.INFO, "extract", "Extracted 503000 rows in 43.2s"),
        log(1.1, LogLevel.INFO, "validate", "Validation passed for 502100 of 503000 rows"),
        log(1.3, LogLevel.WARN, "validate", "Dropped 900 rows failing not_null(customer_id)"),
        log(2.1, LogLevel.INFO, "transform", "Applying transform revenue_rollup_v3"),
        log(3.8, LogLevel.INFO, "transform", "Transform produced 502100 rows"),
        log(4.2, LogLevel.INFO, "load", "Loaded 502100 rows into warehouse.orders_fact"),
        log(5.2, LogLevel.INFO, "publish", "Published snapshot orders_daily/2026-03-14"),
    ]

    return ObservationWindow(
        pipeline=PIPELINE,
        window_start=at(-5),
        window_end=at(10),
        logs=logs,
        metrics=[
            metric(0.8, "rows_extracted", 503_000, "extract", "rows"),
            metric(4.2, "rows_loaded", 502_100, "load", "rows"),
        ],
        runs=[run("run-current", PIPELINE, StageStatus.SUCCESS, stages)],
        baseline_runs=healthy_baseline(PIPELINE),
        schemas=[schema("orders_raw", BASELINE_ORDERS_COLUMNS, row_count=503_000)],
        baseline_schemas=[
            schema("orders_raw", BASELINE_ORDERS_COLUMNS, minutes=-60, row_count=500_000)
        ],
    )


SCENARIOS = {
    "schema_drift": schema_drift,
    "silent_throughput_drop": silent_throughput_drop,
    "cascading_latency": cascading_latency,
    "healthy": healthy,
}


def load_scenario(name: str) -> ObservationWindow:
    builder = SCENARIOS.get(name)
    if builder is None:
        raise KeyError(f"unknown scenario '{name}'. Available: {', '.join(sorted(SCENARIOS))}")
    return builder()
