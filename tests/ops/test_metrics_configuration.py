from __future__ import annotations

import importlib

import pytest

from app.core.config import MetricsConfig
from app.observability import metrics as metrics_module


def test_configure_metrics_non_local_otlp_init_failure_raises(monkeypatch):
    from opentelemetry import metrics as otel_metrics
    from opentelemetry.exporter.otlp.proto.http import (
        metric_exporter as otlp_metric_exporter,
    )

    monkeypatch.setattr(otel_metrics, "get_meter_provider", lambda: object())

    events: list[tuple[str, str]] = []

    def _record(stage: str, status: str) -> None:
        events.append((stage, status))

    class FailingMetricExporter:
        def __init__(self, **_kwargs):
            raise RuntimeError("collector unavailable")

    monkeypatch.setattr(
        otlp_metric_exporter,
        "OTLPMetricExporter",
        FailingMetricExporter,
    )
    monkeypatch.setattr(metrics_module, "record_lifecycle_event", _record)

    with pytest.raises(RuntimeError, match="failed to configure OTLP metric exporter"):
        metrics_module.configure_metrics(
            service_name="northwind-test",
            config=MetricsConfig(
                enabled=True, exporter="otlp", otlp_endpoint="http://bad-endpoint"
            ),
            tracer_endpoint=None,
            environment="production",
        )

    assert ("startup", "metrics_otlp_init_failed") in events


def test_configure_metrics_local_otlp_init_failure_falls_back_to_console(monkeypatch):
    from opentelemetry import metrics as otel_metrics
    from opentelemetry.exporter.otlp.proto.http import (
        metric_exporter as otlp_metric_exporter,
    )

    monkeypatch.setattr(otel_metrics, "get_meter_provider", lambda: object())

    class FailingMetricExporter:
        def __init__(self, **_kwargs):
            raise RuntimeError("collector unavailable")

    monkeypatch.setattr(
        otlp_metric_exporter,
        "OTLPMetricExporter",
        FailingMetricExporter,
    )

    recorder = metrics_module.configure_metrics(
        service_name="northwind-test-local",
        config=MetricsConfig(
            enabled=True, exporter="otlp", otlp_endpoint="http://bad-endpoint"
        ),
        tracer_endpoint=None,
        environment="local",
    )

    assert recorder is not None


def test_reset_counter_cache_rebinds_counter_after_late_provider_configuration(monkeypatch):
    incident_metrics = importlib.import_module("app.observability.incident_metrics")
    incident_metrics = importlib.reload(incident_metrics)

    counters_created: list[str] = []
    emitted: list[tuple[int, dict[str, str]]] = []

    class RecordingCounter:
        def add(self, value: int = 1, attributes=None) -> None:
            emitted.append((value, dict(attributes or {})))

    def build_counter(name: str):
        counters_created.append(name)
        if len(counters_created) == 1:
            return incident_metrics._NoopCounter()
        return RecordingCounter()

    monkeypatch.setattr(incident_metrics, "_build_counter", build_counter)

    incident_metrics.record_auth_failure("pre_configure", "/before")
    incident_metrics.reset_counter_cache()
    incident_metrics.record_auth_failure("invalid_api_key", "/health")

    assert counters_created == ["auth_failures_total", "auth_failures_total"]
    assert emitted == [(1, {"reason": "invalid_api_key", "route": "/health"})]


def test_rate_limit_counter_cache_rebinds_after_late_provider_configuration(monkeypatch):
    rate_limit_metrics = importlib.import_module("app.observability.rate_limit_metrics")
    rate_limit_metrics = importlib.reload(rate_limit_metrics)

    counters_created: list[str] = []
    emitted: list[tuple[int, dict[str, str]]] = []

    class RecordingCounter:
        def add(self, value: int = 1, attributes=None) -> None:
            emitted.append((value, dict(attributes or {})))

    def build_counter(name: str):
        counters_created.append(name)
        if len(counters_created) == 1:
            return rate_limit_metrics._NoopCounter()
        return RecordingCounter()

    monkeypatch.setattr(rate_limit_metrics, "_build_counter", build_counter)

    rate_limit_metrics.record_fallback_event("pre_configure")
    rate_limit_metrics.reset_counter_cache()
    rate_limit_metrics.record_fallback_event("runtime_redis_error_fallback_memory")

    assert counters_created == [
        "rate_limit_backend_fallback_total",
        "rate_limit_backend_fallback_total",
    ]
    assert emitted == [
        (1, {"reason": "runtime_redis_error_fallback_memory"}),
    ]


def test_configure_metrics_resets_incident_counter_cache_after_setting_provider(monkeypatch):
    import opentelemetry.metrics._internal as otel_metrics_internal
    from opentelemetry.sdk.metrics import MeterProvider

    incident_metrics = importlib.import_module("app.observability.incident_metrics")
    incident_metrics = importlib.reload(incident_metrics)

    proxy_provider = otel_metrics_internal._ProxyMeterProvider()
    monkeypatch.setattr(otel_metrics_internal, "_PROXY_METER_PROVIDER", proxy_provider)
    monkeypatch.setattr(otel_metrics_internal, "_METER_PROVIDER", None)
    monkeypatch.setattr(otel_metrics_internal._METER_PROVIDER_SET_ONCE, "_done", False)

    incident_metrics.record_auth_failure("pre_configure", "/before")
    assert "auth_failures_total" in incident_metrics._COUNTER_CACHE

    reset_calls: list[int] = []
    original_reset = metrics_module.reset_incident_counter_cache

    def tracking_reset() -> None:
        reset_calls.append(1)
        original_reset()

    monkeypatch.setattr(metrics_module, "reset_incident_counter_cache", tracking_reset)

    monkeypatch.setattr(metrics_module, "record_lifecycle_event", lambda *_args: None)

    recorder = metrics_module.configure_metrics(
        service_name="northwind-test-cache-reset",
        config=MetricsConfig(enabled=True, exporter="console"),
        tracer_endpoint=None,
        environment="local",
    )

    assert recorder is not None
    assert reset_calls == [1]
    assert incident_metrics._COUNTER_CACHE == {}
    assert isinstance(otel_metrics_internal._METER_PROVIDER, MeterProvider)

    otel_metrics_internal._METER_PROVIDER.shutdown()


def test_configure_metrics_resets_incident_and_rate_limit_caches_when_provider_already_configured(
    monkeypatch,
):
    from opentelemetry import metrics as otel_metrics

    class AlreadyConfiguredProvider:
        _bdp_metrics_configured = True

    incident_metrics = importlib.import_module("app.observability.incident_metrics")
    incident_metrics = importlib.reload(incident_metrics)
    rate_limit_metrics = importlib.import_module("app.observability.rate_limit_metrics")
    rate_limit_metrics = importlib.reload(rate_limit_metrics)

    incident_metrics._COUNTER_CACHE["auth_failures_total"] = object()
    rate_limit_metrics._COUNTER_CACHE["rate_limit_backend_fallback_total"] = object()

    monkeypatch.setattr(otel_metrics, "get_meter_provider", lambda: AlreadyConfiguredProvider())

    class DummyMeter:
        def create_histogram(self, *_args, **_kwargs):
            return object()

    monkeypatch.setattr(otel_metrics, "get_meter", lambda *_args, **_kwargs: DummyMeter())

    recorder = metrics_module.configure_metrics(
        service_name="northwind-test-cache-reset-existing-provider",
        config=MetricsConfig(enabled=True, exporter="console"),
        tracer_endpoint=None,
        environment="local",
    )

    assert recorder is not None
    assert incident_metrics._COUNTER_CACHE == {}
    assert rate_limit_metrics._COUNTER_CACHE == {}


def test_configure_metrics_invalid_exporter_logs_warning_and_records_event(
    monkeypatch, caplog
):
    from opentelemetry import metrics as otel_metrics

    monkeypatch.setattr(otel_metrics, "get_meter_provider", lambda: object())

    events: list[tuple[str, str]] = []

    def _record(stage: str, status: str) -> None:
        events.append((stage, status))

    monkeypatch.setattr(metrics_module, "record_lifecycle_event", _record)

    with caplog.at_level("WARNING"):
        recorder = metrics_module.configure_metrics(
            service_name="northwind-test-invalid-exporter",
            config=MetricsConfig(enabled=True, exporter="invalid-exporter"),
            tracer_endpoint=None,
            environment="production",
        )

    assert recorder is not None
    assert "invalid metrics exporter 'invalid-exporter'" in caplog.text
    assert ("startup", "metrics_invalid_exporter") in events
