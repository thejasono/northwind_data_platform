from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_slo_alignment_checker_passes_with_matching_thresholds(tmp_path, monkeypatch):
    checker = load_ci_checker("check_api_slo_alert_alignment.py")

    docs = tmp_path / "observability-slo.md"
    docs.write_text(
        """
# SLO metrics and alert semantics
- Latency: `http.server.duration` P95 < 300ms on protected read routes.
- Capacity latency budget: `http.server.duration` P99 < 400ms for sustained capacity headroom.
- Error rate: 5xx < 1% per 5m on protected routes.
""",
        encoding="utf-8",
    )

    rules = tmp_path / "api_slo_alerts.yml"
    rules.write_text(
        """
groups:
  - name: api-slo-alerts
    rules:
      - alert: ApiMetricsViaCollectorMissing
        expr: absent_over_time(target_info{job="otel_collector",service_name="backend-data-platform-api"}[10m]) == 1
      - alert: ApiHighErrorRate
        expr: |
          (
            sum(rate(http_server_duration_milliseconds_count{job=\"otel_collector\",service_name=\"backend-data-platform-api\",http_status_code=~\"5..\"}[5m]))
            /
            sum(rate(http_server_duration_milliseconds_count{job=\"otel_collector\",service_name=\"backend-data-platform-api\"}[5m]))
          ) > 0.01
        annotations:
          description: "5xx error rate exceeded 1% for 10m (SLO target is <=1%)."
      - alert: ApiLatencyP95High
        expr: |
          histogram_quantile(
            0.95,
            sum by (le) (rate(http_server_duration_milliseconds_bucket{job=\"otel_collector\",service_name=\"backend-data-platform-api\"}[5m]))
          ) > 300
      - alert: ApiLatencyP99High
        expr: |
          histogram_quantile(
            0.99,
            sum by (le) (rate(http_server_duration_milliseconds_bucket{job=\"otel_collector\",service_name=\"backend-data-platform-api\"}[5m]))
          ) > 400
""",
        encoding="utf-8",
    )

    metrics = tmp_path / "metrics.py"
    metrics.write_text(
        'histogram = meter.create_histogram("http.server.duration", unit="ms")\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOC_PATH", docs)
    monkeypatch.setattr(checker, "RULES_PATH", rules)
    monkeypatch.setattr(checker, "METRICS_PATH", metrics)

    code, _ = run_checker_main(checker)
    assert code == 0


def test_slo_alignment_checker_fails_when_thresholds_drift(tmp_path, monkeypatch):
    checker = load_ci_checker("check_api_slo_alert_alignment.py")

    docs = tmp_path / "observability-slo.md"
    docs.write_text(
        """
- Latency: `http.server.duration` P95 < 300ms on protected read routes.
- Capacity latency budget: `http.server.duration` P99 < 400ms for sustained capacity headroom.
- Error rate: 5xx < 1% per 5m on protected routes.
""",
        encoding="utf-8",
    )
    rules = tmp_path / "api_slo_alerts.yml"
    rules.write_text(
        """
groups:
  - name: api-slo-alerts
    rules:
      - alert: ApiMetricsViaCollectorMissing
        expr: absent_over_time(target_info{job=\"otel_collector\"}[10m]) == 1
      - alert: ApiHighErrorRate
        expr: |
          (x) > 0.02
      - alert: ApiLatencyP95High
        expr: |
          histogram_quantile(0.95, sum by (le) (rate(http_server_duration_milliseconds_bucket[5m]))) > 0.03
      - alert: ApiLatencyP99High
        expr: |
          histogram_quantile(0.99, sum by (le) (rate(http_server_duration_milliseconds_bucket[5m]))) > 0.04
""",
        encoding="utf-8",
    )
    metrics = tmp_path / "metrics.py"
    metrics.write_text(
        'histogram = meter.create_histogram("http.server.duration", unit="s")\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "DOC_PATH", docs)
    monkeypatch.setattr(checker, "RULES_PATH", rules)
    monkeypatch.setattr(checker, "METRICS_PATH", metrics)

    code, _ = run_checker_main(checker)
    assert code == 1
