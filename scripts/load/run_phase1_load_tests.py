from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from psycopg2 import OperationalError  # noqa: E402

from app.db.core import DatabaseCore  # noqa: E402
from app.middleware.rate_limit.backends import (  # noqa: E402
    MemoryRateLimitBackend,
    RedisRateLimitBackend,
)


class _FakeRedisClient:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    async def eval(
        self, _script: str, _numkeys: int, key: str, max_requests: int, ttl_ms: int
    ):
        current = self._counts.get(key, 0) + 1
        self._counts[key] = current
        allowed = 1 if current <= int(max_requests) else 0
        return [allowed, int(ttl_ms)]


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int((len(ordered) - 1) * q)
    return ordered[index]


async def _run_rate_limit_scenario(
    name: str, backend_mode: str, identifiers: list[str], max_requests: int
) -> dict:
    if backend_mode == "redis":
        backend = RedisRateLimitBackend(
            redis_client=_FakeRedisClient(),
            max_requests=max_requests,
            window_seconds=30,
            ttl_seconds=30,
            key_prefix="phase1",
            fallback_backend=MemoryRateLimitBackend(
                max_requests=max_requests,
                window_seconds=30,
                identifier_ttl_seconds=120,
                max_identifiers=10000,
            ),
        )
    else:
        backend = MemoryRateLimitBackend(
            max_requests=max_requests,
            window_seconds=30,
            identifier_ttl_seconds=120,
            max_identifiers=10000,
        )

    latencies: list[float] = []
    allowed = 0
    denied = 0
    started = time.perf_counter()

    async def _invoke(identifier: str) -> None:
        nonlocal allowed, denied
        t0 = time.perf_counter()
        result = await backend.check(identifier)
        latencies.append(time.perf_counter() - t0)
        if result.allowed:
            allowed += 1
        else:
            denied += 1

    await asyncio.gather(*[_invoke(identifier) for identifier in identifiers])
    elapsed = max(time.perf_counter() - started, 1e-9)
    operations = len(identifiers)
    return {
        "scenario": name,
        "backend_mode": backend_mode,
        "dependency_mode": (
            "degraded"
            if backend_mode == "redis"
            and hasattr(backend, "_degraded_to_fallback")
            and backend._degraded_to_fallback
            else "healthy"
        ),
        "operations": operations,
        "throughput_ops_per_second": operations / elapsed,
        "error_rate": 0.0,
        "deny_rate": denied / operations if operations else 0.0,
        "allowed": allowed,
        "denied": denied,
        "latency_seconds": {
            "p50": _quantile(latencies, 0.50),
            "p95": _quantile(latencies, 0.95),
            "p99": _quantile(latencies, 0.99),
            "mean": statistics.fmean(latencies) if latencies else 0.0,
        },
    }


def _run_db_retry_and_circuit_scenario() -> dict:
    db = DatabaseCore(
        "postgresql://placeholder/unused",
        max_retries=4,
        retry_backoff_seconds=0.001,
        circuit_breaker_threshold=3,
        circuit_breaker_reset_seconds=30,
        healthcheck_cache_ttl_seconds=0,
    )

    attempts = {"count": 0}

    def flaky_operation() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise OperationalError("transient failure")
        return "ok"

    started = time.perf_counter()
    db._execute_with_retry(flaky_operation)
    retry_elapsed = time.perf_counter() - started

    db._record_health(success=False, error=OperationalError("pool timeout"))
    db._record_health(success=False, error=OperationalError("pool timeout"))
    db._record_health(success=False, error=OperationalError("pool timeout"))

    circuit_open = False
    try:
        db.check()
    except RuntimeError as exc:
        circuit_open = "circuit breaker open" in str(exc)

    return {
        "scenario": "db_pool_saturation_retry_circuit_breaker",
        "backend_mode": "database",
        "dependency_mode": "degraded",
        "throughput_ops_per_second": 0.0,
        "latency_seconds": {"p50": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0},
        "error_rate": 0.0,
        "deny_rate": 0.0,
        "retry_attempts_until_success": attempts["count"],
        "retry_elapsed_seconds": retry_elapsed,
        "circuit_breaker_open_after_failures": circuit_open,
        "circuit_breaker_threshold": db.circuit_breaker_threshold,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--enforce-budgets", action="store_true")
    return parser.parse_args()


def _validate_budgets(payload: dict) -> list[str]:
    failures: list[str] = []
    for scenario in payload.get("scenarios", []):
        name = scenario.get("scenario", "unknown")
        if scenario.get("backend_mode") in {"memory", "redis"}:
            p95 = float(scenario["latency_seconds"]["p95"])
            p99 = float(scenario["latency_seconds"]["p99"])
            throughput = float(scenario.get("throughput_ops_per_second", 0.0))
            if p95 > 0.03:
                failures.append(
                    f"{name}: p95 latency {p95:.6f}s exceeded 0.030s budget"
                )
            if p99 > 0.06:
                failures.append(
                    f"{name}: p99 latency {p99:.6f}s exceeded 0.060s budget"
                )
            if throughput < 3000:
                failures.append(
                    f"{name}: throughput {throughput:.2f} < 3000 ops/sec budget"
                )
        if name == "db_pool_saturation_retry_circuit_breaker":
            if not scenario.get("circuit_breaker_open_after_failures"):
                failures.append(
                    "db_pool_saturation_retry_circuit_breaker: circuit breaker did not open"
                )
            if int(scenario.get("retry_attempts_until_success", 0)) > 3:
                failures.append(
                    "db_pool_saturation_retry_circuit_breaker: retry attempts exceeded budget of 3"
                )

    return failures


def main() -> None:
    args = parse_args()

    scenarios: list[dict] = []
    for backend in ("memory", "redis"):
        scenarios.append(
            asyncio.run(
                _run_rate_limit_scenario(
                    f"rate_limit_contention_same_key_{backend}",
                    backend_mode=backend,
                    identifiers=["shared-key"] * 1000,
                    max_requests=200,
                )
            )
        )
        scenarios.append(
            asyncio.run(
                _run_rate_limit_scenario(
                    f"rate_limit_contention_mixed_keys_{backend}",
                    backend_mode=backend,
                    identifiers=[f"customer-{i % 100}" for i in range(2000)],
                    max_requests=15,
                )
            )
        )
        scenarios.append(
            asyncio.run(
                _run_rate_limit_scenario(
                    f"rate_limit_contention_anonymous_fallback_{backend}",
                    backend_mode=backend,
                    identifiers=["anonymous"] * 600,
                    max_requests=120,
                )
            )
        )

    scenarios.append(_run_db_retry_and_circuit_scenario())

    payload = {
        "generated_at_epoch_seconds": time.time(),
        "scenarios": scenarios,
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(f"Wrote load baseline: {output_path}")

    if args.enforce_budgets:
        failures = _validate_budgets(payload)
        if failures:
            print("Load budget validation failed:")
            for failure in failures:
                print(f"- {failure}")
            raise SystemExit(1)
        print("Load budget validation passed.")


if __name__ == "__main__":
    main()
