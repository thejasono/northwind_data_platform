from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class _NoopCounter:
    def add(self, _value: int = 1, attributes: dict[str, Any] | None = None) -> None:
        return None


_COUNTER_SPECS: dict[str, str] = {
    "rate_limit_backend_selection_total": "Count of selected rate-limit backends during app startup",
    "rate_limit_backend_fallback_total": "Count of fallback events from Redis to memory backend",
    "rate_limit_backend_errors_total": "Count of Redis backend runtime errors",
    "rate_limit_denied_total": "Count of denied requests by backend",
}
_COUNTER_CACHE: dict[str, object] = {}


def reset_counter_cache() -> None:
    _COUNTER_CACHE.clear()


def _get_meter():
    try:
        from opentelemetry import metrics

        return metrics.get_meter("northwind.rate_limit")
    except Exception:  # noqa: BLE001
        return None


def _build_counter(name: str):
    meter = _get_meter()
    if meter is None:
        return _NoopCounter()
    try:
        return meter.create_counter(name, description=_COUNTER_SPECS[name])
    except Exception:  # noqa: BLE001
        logger.debug("failed_to_create_rate_limit_counter", exc_info=True)
        return _NoopCounter()


def _get_counter(name: str):
    cached_counter = _COUNTER_CACHE.get(name)
    if cached_counter is not None:
        return cached_counter

    counter = _build_counter(name)
    _COUNTER_CACHE[name] = counter
    return counter


def record_backend_selection(backend: str) -> None:
    _get_counter("rate_limit_backend_selection_total").add(
        1, attributes={"backend": backend}
    )


def record_fallback_event(reason: str) -> None:
    _get_counter("rate_limit_backend_fallback_total").add(
        1, attributes={"reason": reason}
    )


def record_backend_error(backend: str, error_type: str) -> None:
    _get_counter("rate_limit_backend_errors_total").add(
        1,
        attributes={"backend": backend, "error_type": error_type},
    )


def record_rate_limit_deny(backend: str, tier: str = "default") -> None:
    _get_counter("rate_limit_denied_total").add(
        1, attributes={"backend": backend, "tier": tier}
    )
