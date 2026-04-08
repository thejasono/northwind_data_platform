from __future__ import annotations

import importlib
from types import SimpleNamespace

from fastapi import FastAPI

from app.core.config import TracingConfig


def test_instrument_psycopg2_tracing_is_idempotent(monkeypatch) -> None:
    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    calls: list[str] = []

    class FakePsycopg2Instrumentor:
        def instrument(self) -> None:
            calls.append("instrument")

    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.instrumentation.psycopg2",
        SimpleNamespace(Psycopg2Instrumentor=FakePsycopg2Instrumentor),
    )

    assert tracing.instrument_psycopg2_tracing() is True
    assert tracing.instrument_psycopg2_tracing() is True
    assert calls == ["instrument"]


def test_instrument_fastapi_skips_second_call_for_same_app(monkeypatch) -> None:
    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    calls: list[str] = []

    class FakeFastAPIInstrumentor:
        @staticmethod
        def instrument_app(app, **_kwargs) -> None:
            calls.append(f"instrument:{id(app)}")

    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.instrumentation.fastapi",
        SimpleNamespace(FastAPIInstrumentor=FakeFastAPIInstrumentor),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry",
        SimpleNamespace(trace=SimpleNamespace(get_tracer_provider=lambda: object())),
    )

    app = SimpleNamespace()
    assert tracing.instrument_fastapi(app) is True
    assert tracing.instrument_fastapi(app) is True
    assert calls == [f"instrument:{id(app)}"]


def test_instrument_fastapi_falls_back_when_instrumentor_missing(monkeypatch) -> None:
    import builtins

    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    app = FastAPI()
    original_import = builtins.__import__

    def _fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "opentelemetry.instrumentation.fastapi":
            raise ImportError("simulated fastapi instrumentation import failure")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _fake_import)

    assert tracing.instrument_fastapi(app) is True
    assert tracing.instrument_fastapi(app) is True
    assert getattr(app, "_bdp_custom_tracing_middleware_installed", False) is True


def test_resolve_trace_exporter_endpoint_appends_traces_path_for_base_url() -> None:
    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    config = TracingConfig(
        service_name="test-service",
        exporter_endpoint="http://otel-collector:4318",
    )

    assert (
        tracing._resolve_trace_exporter_endpoint(config)
        == "http://otel-collector:4318/v1/traces"
    )


def test_resolve_trace_exporter_endpoint_prefers_explicit_traces_url() -> None:
    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    config = TracingConfig(
        service_name="test-service",
        exporter_endpoint="http://otel-collector:4318",
        traces_exporter_endpoint="http://otel-collector:4318/custom/traces",
    )

    assert (
        tracing._resolve_trace_exporter_endpoint(config)
        == "http://otel-collector:4318/custom/traces"
    )


def test_configure_tracing_replaces_proxy_provider(monkeypatch) -> None:
    tracing = importlib.import_module("app.observability.tracing")
    tracing = importlib.reload(tracing)

    class FakeProxyProvider:
        pass

    class FakeSDKProvider:
        def __init__(self, **_kwargs) -> None:
            self.processors: list[object] = []

        def add_span_processor(self, processor) -> None:
            self.processors.append(processor)

    state = {"provider": FakeProxyProvider()}

    def _get_provider():
        return state["provider"]

    def _set_provider(provider) -> None:
        state["provider"] = provider

    class FakeBatchSpanProcessor:
        def __init__(self, exporter) -> None:
            self.exporter = exporter

    class FakeOTLPSpanExporter:
        def __init__(self, endpoint: str) -> None:
            self.endpoint = endpoint

    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry",
        SimpleNamespace(trace=SimpleNamespace(get_tracer_provider=_get_provider, set_tracer_provider=_set_provider)),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.exporter.otlp.proto.http.trace_exporter",
        SimpleNamespace(OTLPSpanExporter=FakeOTLPSpanExporter),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.sdk.resources",
        SimpleNamespace(Resource=SimpleNamespace(create=lambda attrs: attrs)),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.sdk.trace",
        SimpleNamespace(TracerProvider=FakeSDKProvider),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.sdk.trace.sampling",
        SimpleNamespace(
            ALWAYS_OFF=object(),
            ALWAYS_ON=object(),
            ParentBased=lambda sampler: sampler,
            TraceIdRatioBased=lambda ratio: ratio,
        ),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.sdk.trace.export",
        SimpleNamespace(
            BatchSpanProcessor=FakeBatchSpanProcessor,
            ConsoleSpanExporter=object,
            SimpleSpanProcessor=object,
        ),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "opentelemetry.trace",
        SimpleNamespace(NoOpTracerProvider=type("NoOpTracerProvider", (), {})),
    )

    tracing.configure_tracing_with_settings(
        TracingConfig(
            service_name="test-service",
            exporter_endpoint="http://otel-collector:4318",
        )
    )

    assert isinstance(state["provider"], FakeSDKProvider)
    assert len(state["provider"].processors) == 1
