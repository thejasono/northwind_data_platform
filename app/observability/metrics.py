from __future__ import annotations

import logging
from typing import Any, Mapping

from app.core.config import MetricsConfig
from app.observability.incident_metrics import (
    record_lifecycle_event,
    reset_counter_cache as reset_incident_counter_cache,
)
from app.observability.rate_limit_metrics import (
    reset_counter_cache as reset_rate_limit_counter_cache,
)


class HttpMetricsRecorder:
    """Lightweight helper to record HTTP server duration metrics."""

    def __init__(self, histogram):
        # Histogram aggregates numeric measurements (here: request durations)
        # into buckets so you can inspect the distribution (counts per range,
        # min/max/avg, and percentiles) rather than a single average.
        self._histogram = histogram

    def record(self, duration_ms: float, attributes: Mapping[str, Any]) -> None:
        # Record submits one timing value (duration_ms) plus metadata
        # (attributes like route, method, status) to the histogram for aggregation.
        #
        # Type hints:
        # - duration_ms: float means callers should pass a numeric duration in ms.
        # - attributes: Mapping[str, Any] means any dict-like object with string keys
        #   and values of any type.
        if not self._histogram:
            # If the histogram isn't configured (None/False), skip recording to avoid errors.
            return
        try:
            self._histogram.record(duration_ms, attributes=attributes)
        except Exception:  # pragma: no cover - defensive
            # Best-effort telemetry: log and continue. The method returns None anyway,
            # so falling through after logging is expected and does not interrupt callers.
            logging.getLogger(__name__).debug("failed to record metric", exc_info=True)


def configure_metrics(
    service_name: str,
    config: MetricsConfig,
    tracer_endpoint: str | None,
    environment: str = "local",
) -> HttpMetricsRecorder | None:
    """Configure OTLP metrics for the service."""

    if not config.enabled:
        # Metrics are explicitly disabled; skip any provider setup.
        logging.getLogger(__name__).info(
            "metrics disabled via configuration; skipping metric provider setup"
        )
        return None

    try:
        # Import OpenTelemetry metrics components lazily so missing packages
        # don't break the app at import time.
        from opentelemetry import metrics
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (
            ConsoleMetricExporter,
            PeriodicExportingMetricReader,
        )
        from opentelemetry.sdk.metrics.view import View
        from opentelemetry.sdk.resources import Resource

        try:
            # Prefer the public aggregation path when available.
            from opentelemetry.sdk.metrics.aggregation import (  # ok so this function is for the histogram right
                ExplicitBucketHistogramAggregation,
            )
        except ImportError:
            # Fall back for older SDK versions that keep the class in _internal.
            from opentelemetry.sdk.metrics._internal.aggregation import (
                ExplicitBucketHistogramAggregation,
            )
    except ImportError:
        # If OTEL metrics packages aren't installed, skip metrics entirely.
        logging.getLogger(__name__).info(
            "OpenTelemetry metrics packages not installed; skipping metrics."
        )
        return None

    # If a meter provider was already configured earlier, reuse it and just
    # create/return a histogram-backed recorder.
    if getattr(metrics.get_meter_provider(), "_bdp_metrics_configured", False):
        # okay so how does _get_meter_provider work exactly. Is it an attribute in the metrics object. Also I thought hte metrics objest was
        reset_incident_counter_cache()
        reset_rate_limit_counter_cache()
        histogram = metrics.get_meter(service_name).create_histogram(
            "http.server.duration", description="HTTP server latency", unit="ms"
        )
        return HttpMetricsRecorder(histogram)

    exporter = None
    is_local_env = environment.strip().lower() == "local"
    configured_exporter = str(config.exporter or "").strip().lower() or "otlp"
    # Prefer an explicit OTLP endpoint, otherwise fall back to the tracing endpoint.
    endpoint = config.otlp_endpoint or tracer_endpoint
    if configured_exporter == "otlp":
        if not endpoint:
            message = (
                "metrics exporter is set to OTLP but no OTLP endpoint was configured"
            )
            if not is_local_env:
                record_lifecycle_event("startup", "metrics_otlp_init_failed")
                raise RuntimeError(message)
            logging.getLogger(__name__).warning(
                "%s; falling back to console exporter in local environment", message
            )
        else:
            try:
                # Configure OTLP HTTP exporter for metrics.
                exporter = OTLPMetricExporter(endpoint=endpoint)
            except Exception as exc:  # noqa: BLE001
                if not is_local_env:
                    record_lifecycle_event("startup", "metrics_otlp_init_failed")
                    raise RuntimeError(
                        "failed to configure OTLP metric exporter in non-local environment"
                    ) from exc
                # In local dev, keep startup non-blocking and emit to console.
                logging.getLogger(__name__).warning(
                    "failed to configure OTLP metric exporter; falling back to console exporter in local environment",
                    extra={"error": str(exc)},
                )
                exporter = None
    elif configured_exporter != "console":
        logging.getLogger(__name__).warning(
            "invalid metrics exporter '%s'; falling back to console exporter",
            configured_exporter,
        )
        record_lifecycle_event("startup", "metrics_invalid_exporter")

    if not exporter:
        # Final fallback: write metrics to stdout.
        exporter = ConsoleMetricExporter()

    # Periodically flush metrics using the configured exporter.
    reader = PeriodicExportingMetricReader(exporter)
    provider = MeterProvider(
        # Attach service identity to all metric data.
        resource=Resource.create({"service.name": service_name}),
        metric_readers=[reader],
        views=[
            View(
                instrument_name="http.server.duration",
                # Use explicit histogram bucket boundaries from config (ms).
                aggregation=ExplicitBucketHistogramAggregation(
                    boundaries=tuple(config.histogram_boundaries_ms)
                ),
            )
        ],
    )
    # Mark the provider so repeated setup can reuse it without reconfiguring.
    provider._bdp_metrics_configured = True  # type: ignore[attr-defined]
    metrics.set_meter_provider(provider)
    reset_incident_counter_cache()
    reset_rate_limit_counter_cache()
    # Create the histogram instrument used by HttpMetricsRecorder.
    meter = metrics.get_meter(service_name)
    histogram = meter.create_histogram(
        "http.server.duration", description="HTTP server latency", unit="ms"
    )
    return HttpMetricsRecorder(histogram)


def shutdown_metrics() -> None:
    """Flush and shut down the metric reader if available. Remember that a opentelemetry is made up of  a metric, logger and spanner and each have their own SDK/provider. This function is about metric logic"""

    try:
        # Import OpenTelemetry metrics at runtime to avoid a hard dependency.
        from opentelemetry import metrics
    except ImportError:
        # If the package isn't installed, there's nothing to shut down.
        logging.getLogger(__name__).info(
            "OpenTelemetry metrics packages not installed; nothing to shut down."
        )
        return

    # Fetch the active meter provider (may be a no-op provider).
    provider = metrics.get_meter_provider()
    try:
        # Force flush metrics if the provider supports it.
        # This pushes any buffered/batched metrics through the exporter chain immediately.
        flush = getattr(provider, "force_flush", None)
        if callable(flush):
            flush()
        # Shut down the provider if a shutdown hook is available.
        # This stops background processing, releases resources, and prevents further exports.
        shutdown = getattr(provider, "shutdown", None)
        if callable(shutdown):
            shutdown()
    except Exception:  # pragma: no cover - defensive
        # Log and swallow failures to avoid breaking shutdown paths.
        logging.getLogger(__name__).exception("Failed to shut down metrics provider")
