#!/usr/bin/env python3
"""Verify API SLO documentation values stay aligned with Prometheus alert thresholds."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from scripts.ci.compose_parsing import load_text

DOC_PATH = Path("docs/domains/operations/observability-slo.md")
RULES_PATH = Path("prometheus/rules/api_slo_alerts.yml")
METRICS_PATH = Path("app/observability/metrics.py")
EXPECTED_COLLECTOR_JOB = "otel_collector"
EXPECTED_SERVICE_NAME = "backend-data-platform-api"

def _parse_doc_targets(text: str) -> tuple[float, float, float]:
    p95_match = re.search(r"P95\s*<\s*([0-9]+(?:\.[0-9]+)?)\s*ms", text, re.IGNORECASE)
    p99_match = re.search(r"P99\s*<\s*([0-9]+(?:\.[0-9]+)?)\s*ms", text, re.IGNORECASE)
    error_match = re.search(r"5xx\s*<\s*([0-9]+(?:\.[0-9]+)?)%", text, re.IGNORECASE)
    if not p95_match:
        raise ValueError("Could not parse p95 latency SLO target from docs/domains/operations/observability-slo.md")
    if not p99_match:
        raise ValueError("Could not parse p99 latency budget target from docs/domains/operations/observability-slo.md")
    if not error_match:
        raise ValueError("Could not parse error-rate SLO target from docs/domains/operations/observability-slo.md")
    return float(p95_match.group(1)), float(p99_match.group(1)), float(error_match.group(1)) / 100.0


def _extract_alert_body(rules_text: str, alert_name: str) -> str:
    block_pattern = re.compile(
        rf"-\s*alert:\s*{re.escape(alert_name)}\n(?P<body>.*?)(?:\n\s*-\s*alert:|\Z)",
        re.DOTALL,
    )
    block_match = block_pattern.search(rules_text)
    if not block_match:
        raise ValueError(f"Missing alert in rules file: {alert_name}")
    return block_match.group("body")


def _extract_threshold(alert_body: str, alert_name: str) -> float:
    threshold_match = re.search(r">\s*([0-9]+(?:\.[0-9]+)?)", alert_body)
    if not threshold_match:
        raise ValueError(f"Could not parse threshold for alert: {alert_name}")
    return float(threshold_match.group(1))


def _extract_annotation_percent(alert_body: str, alert_name: str) -> float:
    description_match = re.search(r'description:\s*"([^"]+)"', alert_body)
    if not description_match:
        raise ValueError(f"Missing description annotation for alert: {alert_name}")
    percent_match = re.search(r"([0-9]+(?:\.[0-9]+)?)%", description_match.group(1))
    if not percent_match:
        raise ValueError(
            f"Could not parse percentage from description annotation for alert: {alert_name}"
        )
    return float(percent_match.group(1)) / 100.0


def _check_instrumentation_unit(metrics_text: str) -> bool:
    return bool(
        re.search(
            r"create_histogram\(\s*\"http\.server\.duration\".*?unit\s*=\s*\"ms\"",
            metrics_text,
            re.DOTALL,
        )
    )


def main() -> int:
    try:
        doc_text = load_text(DOC_PATH)
        rules_text = load_text(RULES_PATH)
        metrics_text = load_text(METRICS_PATH)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    failures: list[str] = []

    try:
        doc_p95_ms, doc_p99_ms, doc_error_ratio = _parse_doc_targets(doc_text)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    try:
        availability_alert_body = _extract_alert_body(rules_text, "ApiMetricsViaCollectorMissing")
        error_alert_body = _extract_alert_body(rules_text, "ApiHighErrorRate")
        p95_alert_body = _extract_alert_body(rules_text, "ApiLatencyP95High")
        p99_alert_body = _extract_alert_body(rules_text, "ApiLatencyP99High")
        rule_error_ratio = _extract_threshold(error_alert_body, "ApiHighErrorRate")
        rule_error_annotation_ratio = _extract_annotation_percent(error_alert_body, "ApiHighErrorRate")
        rule_p95_ms = _extract_threshold(p95_alert_body, "ApiLatencyP95High")
        rule_p99_ms = _extract_threshold(p99_alert_body, "ApiLatencyP99High")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    expected_target_info = f'target_info{{job="{EXPECTED_COLLECTOR_JOB}",service_name="{EXPECTED_SERVICE_NAME}"}}'
    if expected_target_info not in availability_alert_body:
        failures.append(
            f"Availability alert must check collector-exported target_info for service_name={EXPECTED_SERVICE_NAME}"
        )

    for alert_name, body in (
        ("ApiHighErrorRate", error_alert_body),
        ("ApiLatencyP95High", p95_alert_body),
        ("ApiLatencyP99High", p99_alert_body),
    ):
        if f'job="{EXPECTED_COLLECTOR_JOB}"' not in body or f'service_name="{EXPECTED_SERVICE_NAME}"' not in body:
            failures.append(
                f"{alert_name} must be scoped to job={EXPECTED_COLLECTOR_JOB} and service_name={EXPECTED_SERVICE_NAME}"
            )

    if "http_server_duration_milliseconds_bucket" not in rules_text:
        failures.append("Latency alert expression must use http_server_duration_milliseconds_bucket")

    if abs(rule_error_ratio - rule_error_annotation_ratio) > 1e-12:
        failures.append(
            "ApiHighErrorRate annotation mismatch: "
            f"expr={rule_error_ratio:.6f}, description={rule_error_annotation_ratio:.6f}"
        )

    if abs(rule_error_ratio - doc_error_ratio) > 1e-12:
        failures.append(
            f"ApiHighErrorRate threshold mismatch: rules={rule_error_ratio:.6f}, docs={doc_error_ratio:.6f}"
        )

    if abs(rule_p95_ms - doc_p95_ms) > 1e-9:
        failures.append(
            f"ApiLatencyP95High threshold mismatch: rules={rule_p95_ms:.3f}ms, docs={doc_p95_ms:.3f}ms"
        )

    if abs(rule_p99_ms - doc_p99_ms) > 1e-9:
        failures.append(
            f"ApiLatencyP99High threshold mismatch: rules={rule_p99_ms:.3f}ms, docs={doc_p99_ms:.3f}ms"
        )

    if doc_p99_ms < doc_p95_ms:
        failures.append(
            f"Latency SLO consistency failure in docs: p99 target ({doc_p99_ms:.3f}ms) must be >= p95 target ({doc_p95_ms:.3f}ms)"
        )

    if rule_p99_ms < rule_p95_ms:
        failures.append(
            f"Latency alert consistency failure in rules: ApiLatencyP99High ({rule_p99_ms:.3f}ms) must be >= ApiLatencyP95High ({rule_p95_ms:.3f}ms)"
        )

    for alert_name, threshold in (("ApiLatencyP95High", rule_p95_ms), ("ApiLatencyP99High", rule_p99_ms)):
        if threshold < 1.0:
            failures.append(
                f"{alert_name} threshold appears to be in seconds ({threshold}); expected milliseconds to match histogram unit"
            )

    if not _check_instrumentation_unit(metrics_text):
        failures.append('Instrumentation unit mismatch: expected create_histogram(..., unit="ms") for http.server.duration')

    if failures:
        print("API SLO alert alignment check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print(
        "API SLO alert alignment check passed "
        f"(p95={doc_p95_ms:.0f}ms, p99={doc_p99_ms:.0f}ms, error_rate={doc_error_ratio*100:.2f}%, instrumentation_unit=ms)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
