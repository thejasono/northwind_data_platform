from __future__ import annotations

import logging
from urllib.parse import urlparse, urlunparse

from app.core.config import TracingConfig

ALLOWED_SPAN_ATTRIBUTE_KEYS = frozenset(
    {
        "service.name",
        "span.name",
        "span.kind",
        "status.code",
        "http.method",
        "http.route",
        "http.status_code",
        "net.peer.name",
        "db.system",
    }
)

BLOCKED_SPAN_ATTRIBUTE_KEYS = frozenset(
    {
        "http.request.body",
        "http.response.body",
        "http.request.header.authorization",
        "http.request.header.cookie",
        "enduser.id",
        "user.email",
        "customer.email",
        "customer.phone",
        "payment.card_number",
        "payment.cvv",
    }
)

_INSTRUMENTED_FASTAPI_APP_IDS: set[int] = set()
_PSYCOPG2_INSTRUMENTED = False


def _resolve_trace_exporter_endpoint(config: TracingConfig) -> str | None:
    """Resolve the OTLP HTTP traces endpoint with sane defaults.

    OTEL exporters expect traces over HTTP at /v1/traces. When only the base
    endpoint is configured (e.g., http://otel-collector:4318), append the
    traces path so spans are routed to the correct collector endpoint.
    """

    explicit_traces_endpoint = str(config.traces_exporter_endpoint or "").strip()
    if explicit_traces_endpoint:
        return explicit_traces_endpoint

    base_endpoint = str(config.exporter_endpoint or "").strip()
    if not base_endpoint:
        return None

    parsed = urlparse(base_endpoint)
    if parsed.scheme not in {"http", "https"}:
        return base_endpoint

    path = parsed.path or ""
    if path in {"", "/"}:
        return urlunparse(parsed._replace(path="/v1/traces"))
    return base_endpoint


def configure_tracing_with_settings(config: TracingConfig) -> None:
    """Configure tracing using application settings."""
    try:
        from opentelemetry import (  # Trace API: access global provider and tracers.
            trace,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # OTLP exporter via HTTP/protobuf.
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import (  # Standard metadata attached to spans.
            Resource,
        )
        from opentelemetry.sdk.trace import (  # SDK provider that records spans.
            TracerProvider,
        )
        from opentelemetry.sdk.trace.export import (  # Processors/exporters for spans.
            BatchSpanProcessor,
            ConsoleSpanExporter,
            SimpleSpanProcessor,
        )
        from opentelemetry.trace import NoOpTracerProvider  # Provider that drops spans.
    except ImportError:
        # No-op if OpenTelemetry isn't installed.
        logging.getLogger(__name__).info(
            "OpenTelemetry packages not installed; tracing disabled."
        )
        return

    # Resolve a sampler from configuration (always-on/off, parent-based, ratio-based).
    sampler = _resolve_sampler(
        config
    )  # resolve sampler selects what spans are selected by the sampler
    # Reads TracingConfig (defined in app/config.py, loaded from env/defaults) to decide sampler behavior.

    # OpenTelemetry trace API: the global provider is the root "factory" for tracers.
    # If nothing set it defaults to a NoOp provider (spans are dropped).
    provider = trace.get_tracer_provider()
    # get_tracer_provider uses the built-in trace API method to get the global tracer provider that is there by default.
    # We don't actually have to initialize anything here unless we wanted to create a custom provider that, for example, configures a specific sampler, exporter, or resource metadata.”

    if getattr(provider, "_bdp_tracing_configured", False):
        # Idempotency guard to avoid reconfiguring processors/exporters. We check whether the provider is already configured (via _bdp_tracing_configured); so if getattr is true, we exit because nothing needs to change.
        return
        # If it’s False, the guard doesn’t trigger, so the function continues and proceeds with the normal tracing setup (create or reuse a provider, configure exporters/processors, and then set _bdp_tracing_configured = True at the end).

    # If nothing is configured, trace.get_tracer_provider() returns a NoOp provider (drops spans).
    provider = trace.get_tracer_provider()

    if isinstance(provider, NoOpTracerProvider) or not hasattr(  # type: ignore[attr-defined]
        provider, "add_span_processor"
    ):
        # Create a real provider when the current one is a NoOpTracerProvider.
        # Newer OTEL versions expose a ProxyTracerProvider by default, which also
        # cannot accept span processors until replaced with an SDK provider.
        # Resource adds standard metadata to every span (service name is required for most backends).
        resource = Resource.create({"service.name": config.service_name})
        # SDK TracerProvider is the concrete implementation that records spans.
        provider = TracerProvider(resource=resource, sampler=sampler)
        # Register the provider globally so all tracers use it.
        trace.set_tracer_provider(provider)

    # okay now we need to configure the exporter
    exporter = None
    trace_exporter_endpoint = _resolve_trace_exporter_endpoint(config)
    if trace_exporter_endpoint:  # check whether an exporter endpoint is set in config
        try:
            # Prefer OTLP exporter when configured.
            exporter = OTLPSpanExporter(
                endpoint=trace_exporter_endpoint
            )  # set the exporter
            # BatchSpanProcessor buffers spans for throughput and lower overhead.
            span_processor = BatchSpanProcessor(exporter)  # create the span processor
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "failed to configure OTLP exporter; falling back to console exporter",
                extra={"error": str(exc)},
            )  # if anything fails we log it
            exporter = None  # and reset the exporter back to nothing

    if not exporter:  # if there is no exporter (e.g., not configured or setup failed)
        # Fallback to console exporter when OTLP isn't configured/available.
        # ConsoleSpanExporter prints spans to stdout; SimpleSpanProcessor exports immediately.
        span_processor = SimpleSpanProcessor(ConsoleSpanExporter())

    # Attach the processor so spans are exported.
    provider.add_span_processor(span_processor)
    # Mark configured to prevent reconfiguration on subsequent calls.
    provider._bdp_tracing_configured = True


def shutdown_tracing() -> None:
    """Flush and shut down the tracer provider's span processors if available."""

    try:
        from opentelemetry import trace  # import trace to access the global provider
    except ImportError:
        logging.getLogger(__name__).info(
            "OpenTelemetry packages not installed; nothing to shut down."
        )
        return
    # If OpenTelemetry isn't installed, there's nothing to clean up.

    # trace (the module) is the OpenTelemetry *API* entrypoint: it exposes global helpers like
    # get_tracer_provider() and returns whatever provider is currently registered.
    # The SDK tracer provider is the *concrete implementation* (from opentelemetry.sdk.trace)
    # that owns span processors/exporters and therefore can actually flush/shutdown.
    # If only the API is present (or an app hasn't installed/configured the SDK provider),
    # trace.get_tracer_provider() may return a proxy/no-op provider that does NOT implement
    # force_flush()/shutdown(). That’s why we use getattr + callable defensively below.
    provider = trace.get_tracer_provider()  # fetch the current global provider

    try:
        # force_flush(): asks the provider (and its span processors/exporters) to immediately flush
        # any buffered spans.
        #
        # "Buffered spans" here means: spans that have ended but have not yet been exported.
        # With a BatchSpanProcessor, ended spans are queued in memory and exported in batches
        # on a schedule; force_flush() requests that anything pending in that queue be exported now.
        flush = getattr(
            provider, "force_flush", None
        )  # check if provider supports force_flush

        # callable(...): built-in predicate that returns True if the object can be called like a function.
        # We use it defensively so we only call force_flush()/shutdown() when the attribute exists and is
        # actually a method (important because proxy/no-op providers may not implement these).
        if callable(flush):  # only call if the method exists and is callable
            flush()

        # shutdown(): asks the provider and its processors/exporters to finish cleanly and release resources.
        # Typically this includes:
        # - flushing any remaining buffered spans,
        # - stopping background worker threads started internally by span processors
        #   (e.g., BatchSpanProcessor runs a worker thread to export spans periodically),
        # - closing exporter resources such as network connections.
        #
        # "Exporter network connections" depends on what exporter your tracing setup configured.
        # Example: an OTLP exporter may hold HTTP/gRPC connections to an OpenTelemetry Collector;
        # shutdown() tells it to close those cleanly.
        shutdown = getattr(
            provider, "shutdown", None
        )  # we retrieve the attribute named shutdown (expected to be a method/bound method) if present; otherwise we get None.
        if callable(shutdown):  # we then run shutdown (assuming it exists)
            shutdown()

    except Exception:  # pragma: no cover - defensive
        logging.getLogger(__name__).exception("Failed to shut down tracing provider")


def instrument_fastapi(app) -> bool:
    """Instrument a FastAPI app for tracing; returns True if instrumentation succeeds."""

    from opentelemetry import trace

    app_id = id(app)
    if app_id in _INSTRUMENTED_FASTAPI_APP_IDS:
        return True

    if getattr(app, "_is_instrumented_by_opentelemetry", False):
        _INSTRUMENTED_FASTAPI_APP_IDS.add(app_id)
        return True

    def _install_custom_fastapi_middleware() -> bool:
        """Fallback when FastAPI instrumentor isn't importable in runtime images."""

        if getattr(app, "_bdp_custom_tracing_middleware_installed", False):
            _INSTRUMENTED_FASTAPI_APP_IDS.add(app_id)
            return True
        try:
            from opentelemetry.trace import SpanKind

            tracer = trace.get_tracer("app.observability.fastapi_fallback")

            @app.middleware("http")
            async def _trace_requests(request, call_next):  # type: ignore[no-redef]
                route = request.url.path
                with tracer.start_as_current_span(
                    f"{request.method} {route}",
                    kind=SpanKind.SERVER,
                ) as span:
                    span.set_attribute("http.method", request.method)
                    span.set_attribute("http.route", route)
                    response = await call_next(request)
                    span.set_attribute("http.status_code", int(response.status_code))
                    return response

            app._bdp_custom_tracing_middleware_installed = True
            _INSTRUMENTED_FASTAPI_APP_IDS.add(app_id)
            return True
        except RuntimeError as exc:
            if "Cannot add middleware after an application has started" in str(exc):
                logging.getLogger(__name__).warning(
                    "fastapi tracing fallback middleware skipped because app startup already began"
                )
                return False
            raise

    try:
        # Import OpenTelemetry tracing and FastAPI instrumentation lazily.
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    except ImportError:
        # Fall back to lightweight request tracing middleware.
        logging.getLogger(__name__).info(
            "OpenTelemetry FastAPI instrumentation not installed; using fallback middleware."
        )
        return _install_custom_fastapi_middleware()

    # Use the current tracer provider to wire tracing into FastAPI.
    # This is the SDK/provider that owns span creation and export configuration.
    tracer_provider = trace.get_tracer_provider()

    def _safe_request_hook(span, scope) -> None:
        """Attach a narrow allowlist of route-level attributes only."""

        if span is None or not span.is_recording():
            return

        method = scope.get("method")
        route = scope.get("path")
        if method:
            span.set_attribute("http.method", method)
        if route:
            span.set_attribute("http.route", route)

    def _safe_response_hook(span, scope, message) -> None:
        """Attach status code only; never attach headers or body data."""

        if span is None or not span.is_recording():
            return

        status = message.get("status")
        if status is not None:
            span.set_attribute("http.status_code", int(status))

    # Instrument FastAPI by attaching OpenTelemetry middleware and hooks.
    # This auto-creates spans for incoming requests, records attributes, and propagates context.
    # "Instrument" here means enabling tracing via middleware (not a metrics instrument handle).
    # FastAPIInstrumentor is the helper that wires the OpenTelemetry ASGI middleware into the app.
    try:
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider,
            server_request_hook=_safe_request_hook,
            client_response_hook=_safe_response_hook,
        )
    except RuntimeError as exc:
        if "Cannot add middleware after an application has started" in str(exc):
            logging.getLogger(__name__).warning(
                "fastapi tracing instrumentation skipped because app startup already began"
            )
            if getattr(app, "_is_instrumented_by_opentelemetry", False):
                _INSTRUMENTED_FASTAPI_APP_IDS.add(app_id)
                return True
            return _install_custom_fastapi_middleware()
        raise
    _INSTRUMENTED_FASTAPI_APP_IDS.add(app_id)
    return True


def instrument_psycopg2_tracing() -> bool:
    """Instrument psycopg2 for tracing; returns True if instrumentation succeeds."""

    try:
        # Import the psycopg2 instrumentor lazily to avoid hard dependency.
        from opentelemetry.instrumentation.psycopg2 import Psycopg2Instrumentor
    except ImportError:
        # If the package isn't installed, skip instrumentation.
        logging.getLogger(__name__).info(
            "OpenTelemetry psycopg2 instrumentation not installed; skipping."
        )
        return False

    global _PSYCOPG2_INSTRUMENTED
    if _PSYCOPG2_INSTRUMENTED:
        return True

    # Auto-instrumentation: this patches psycopg2 so every DB operation automatically  creates spans without needing manual context managers like:
    #   with tracer.start_as_current_span("db.query"):
    #       ...
    # The instrumentor wraps cursor/connection methods, starts a span when a query
    # executes, and ends it when the call completes, using the current trace context.
    # That means spans are emitted implicitly for each query, then exported via the
    # global TracerProvider configured at startup.
    Psycopg2Instrumentor().instrument()
    _PSYCOPG2_INSTRUMENTED = True
    return True


def _resolve_sampler(config: TracingConfig):
    """
    Choose and return an OpenTelemetry Sampler based on TracingConfig.

    A "sampler" decides which spans (and therefore which traces) are *recorded* and exported.
    This function returns a sampler object that will be plugged into the TracerProvider, so
    the SDK can make sampling decisions consistently for all spans created in this process.
    """
    from opentelemetry.sdk.trace.sampling import (
        ALWAYS_OFF,
        ALWAYS_ON,
        ParentBased,
        TraceIdRatioBased,
    )

    # Normalize the config string so comparisons are case-insensitive.
    # (If config.sampler is None/empty, treat it as "".)
    sampler = (config.sampler or "").lower()

    # Build a ratio-based sampler once so it can be reused in multiple modes.
    # TraceIdRatioBased(r) samples a fraction of *root* traces based on trace ID,
    # where r is in [0.0, 1.0].
    #
    # Why create this even if we might not use it?
    # Because multiple config modes depend on the same ratio sampler:
    #   - "traceidratio" uses it directly
    #   - "parentbased_traceidratio" wraps it
    #   - the default fallback at the end also wraps it
    ratio_sampler = TraceIdRatioBased(config.sampler_ratio)

    # The point of this whole section:
    # Return the correct Sampler implementation based on the configured string.
    # The returned object is what the TracerProvider will use to decide whether to
    # record/export spans.

    if sampler == "always_on":
        # Record every span (no sampling).
        return ALWAYS_ON

    if sampler == "always_off":
        # Record nothing (all spans dropped).
        return ALWAYS_OFF

    if sampler == "traceidratio":
        # Apply ratio sampling at the root trace level.
        # Child spans generally follow from the root only if context is propagated,
        # but without ParentBased you can more easily end up with partial traces.
        return ratio_sampler

    if sampler == "parentbased_traceidratio":
        # ParentBased means:
        #   - if there's a parent span, follow the parent's sampling decision
        #   - if it's a root span (no parent), use the provided "root sampler"
        # Here, the root sampler is ratio-based.
        return ParentBased(ratio_sampler)

    if sampler == "parentbased_always_off":
        # If there's a parent, inherit its decision; if root, always drop.
        return ParentBased(ALWAYS_OFF)

    if sampler == "parentbased_always_on":
        # If there's a parent, inherit its decision; if root, always record.
        return ParentBased(ALWAYS_ON)

    # Default fallback:
    # ParentBased(ratio_sampler) is a common safe default because:
    #   - it avoids "partial traces" (child spans sampled differently than the parent)
    #   - it still limits volume by sampling root traces by ratio
    #
    # Concretely:
    #   - If there is a parent span: follow the parent's sampling decision.
    #   - If this is a root span: sample using the ratio-based sampler.
    return ParentBased(ratio_sampler)
