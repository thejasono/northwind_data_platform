import importlib
import os
import sys

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider


@pytest.mark.skipif(
    os.getenv("ENABLE_OTEL_TESTS", "1") != "1",
    reason="optional otel integration suite disabled (ENABLE_OTEL_TESTS!=1)",
)
def test_observability_initializes_with_otel_env(monkeypatch):
    import opentelemetry.trace as otel_trace_internal

    monkeypatch.setattr(otel_trace_internal, "_TRACER_PROVIDER", None)
    monkeypatch.setattr(otel_trace_internal._TRACER_PROVIDER_SET_ONCE, "_done", False)
    trace.set_tracer_provider(TracerProvider())
    import opentelemetry.metrics._internal as otel_metrics_internal

    proxy_provider = otel_metrics_internal._ProxyMeterProvider()
    monkeypatch.setattr(otel_metrics_internal, "_PROXY_METER_PROVIDER", proxy_provider)
    monkeypatch.setattr(otel_metrics_internal, "_METER_PROVIDER", None)
    monkeypatch.setattr(otel_metrics_internal._METER_PROVIDER_SET_ONCE, "_done", False)

    monkeypatch.setenv("API_KEYS", "otel-key")
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "http://collector:4318/v1/metrics"
    )
    monkeypatch.delenv("METRICS_EXPORTER", raising=False)
    monkeypatch.setenv("METRICS_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", "1000")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost:5432/not-used")

    from opentelemetry.exporter.otlp.proto.http import (
        metric_exporter as otlp_metric_exporter,
    )
    from opentelemetry.exporter.otlp.proto.http import (
        trace_exporter as otlp_trace_exporter,
    )

    exporter_endpoints: dict[str, str | None] = {}

    class FakeSpanExporter:
        def __init__(self, endpoint=None, **_kwargs):
            exporter_endpoints["trace"] = endpoint

        def export(self, _spans):
            return None

        def shutdown(self, *_args, **_kwargs):
            return None

        def force_flush(self, *_args, **_kwargs):
            return True

    class FakeMetricExporter:
        def __init__(self, endpoint=None, **_kwargs):
            exporter_endpoints["metric"] = endpoint
            self._preferred_temporality = {}
            self._preferred_aggregation = {}

        def export(self, *_args, **_kwargs):
            return None

        def shutdown(self, *_args, **_kwargs):
            return None

        def force_flush(self, *_args, **_kwargs):
            return True

    monkeypatch.setattr(otlp_trace_exporter, "OTLPSpanExporter", FakeSpanExporter)
    monkeypatch.setattr(otlp_metric_exporter, "OTLPMetricExporter", FakeMetricExporter)

    for module in (
        "app.core.config",
        "app.db",
        "app.observability",
        "app.runtime.main",
    ):
        sys.modules.pop(module, None)

    app_config = importlib.import_module("app.core.config")
    app_database = importlib.import_module("app.db")
    app_main = importlib.import_module("app.runtime.main")
    lifecycle_runtime = importlib.import_module("app.lifecycle.runtime")

    importlib.reload(app_config)
    importlib.reload(app_database)
    importlib.reload(lifecycle_runtime)
    importlib.reload(app_main)

    class DummyDb:
        closed = False

        def _get_pool(self):
            return self

        def check(self):
            return None

        def run_migrations(self, *args, **kwargs):
            return None

        def close(self):
            self.closed = True

    dummy_db = DummyDb()
    app_main.db = dummy_db
    lifecycle_runtime.db = dummy_db
    app_main.app.dependency_overrides[app_main.get_db] = lambda: dummy_db

    with TestClient(app_main.app, headers={"X-API-Key": "otel-key"}) as client:
        resp = client.get("/health")
        assert resp.status_code == 200

    assert (
        getattr(trace.get_tracer_provider(), "_bdp_tracing_configured", False) is True
    )
    assert exporter_endpoints.get("trace") == "http://collector:4318/v1/traces"
    assert exporter_endpoints.get("metric") == "http://collector:4318/v1/metrics"
