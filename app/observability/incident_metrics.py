from __future__ import annotations

from typing import Any


class _NoopCounter:
    def add(self, _value: int = 1, attributes: dict[str, Any] | None = None) -> None:
        return None


_COUNTER_SPECS: dict[str, str] = {
    "auth_failures_total": "Count of API authentication/authorization failures",
    "readiness_failures_total": "Count of readiness dependency failures",
    "dependency_failures_total": "Count of dependency failures by component",
    "app_lifecycle_events_total": "Count of startup and shutdown lifecycle events",
}
_COUNTER_CACHE: dict[str, object] = {}


def reset_counter_cache() -> None:
    _COUNTER_CACHE.clear()


def _get_meter():
    try:
        from opentelemetry import metrics

        return metrics.get_meter("northwind.incident_response")
    except Exception:  # noqa: BLE001
        return None


def _build_counter(name: str):
    meter = _get_meter()
    if meter is None:
        return _NoopCounter()
    try:
        return meter.create_counter(name, description=_COUNTER_SPECS[name])
    except Exception:  # noqa: BLE001
        return _NoopCounter()


def _get_counter(name: str):
    cached_counter = _COUNTER_CACHE.get(name)
    if cached_counter is not None:
        return cached_counter

    counter = _build_counter(name)
    _COUNTER_CACHE[name] = counter
    return counter


def record_auth_failure(reason: str, route: str) -> None:
    _get_counter("auth_failures_total").add(
        1, attributes={"reason": reason, "route": route}
    )


def record_readiness_failure(component: str, error: str) -> None:
    _get_counter("readiness_failures_total").add(
        1, attributes={"component": component, "error": error}
    )


def record_dependency_failure(component: str, operation: str) -> None:
    _get_counter("dependency_failures_total").add(
        1,
        attributes={"component": component, "operation": operation},
    )


def record_lifecycle_event(stage: str, status: str) -> None:
    _get_counter("app_lifecycle_events_total").add(
        1, attributes={"stage": stage, "status": status}
    )
