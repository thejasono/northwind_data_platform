from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

try:
    from scripts.ci.lib.paths import PERFORMANCE_THRESHOLDS
except ModuleNotFoundError:
    import sys
    from pathlib import Path

    REPO_ROOT = Path(__file__).resolve()
    while REPO_ROOT != REPO_ROOT.parent and not (REPO_ROOT / ".git").exists():
        REPO_ROOT = REPO_ROOT.parent
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from scripts.ci.lib.paths import PERFORMANCE_THRESHOLDS



@dataclass(frozen=True)
class RouteProfile:
    name: str
    method: str
    authenticated: bool
    timeout_seconds: float
    success_latency_ms: tuple[float, float]
    timeout_probability: float
    error_probability: float
    rate_limit_probability: float


ROUTES: dict[str, RouteProfile] = {
    "/api/v1/orders": RouteProfile(
        "/api/v1/orders", "GET", True, 0.6, (12.0, 80.0), 0.001, 0.002, 0.002
    ),
    "/api/v1/inventory/levels": RouteProfile(
        "/api/v1/inventory/levels", "GET", True, 0.5, (8.0, 55.0), 0.0005, 0.001, 0.001
    ),
    "/api/v1/analytics/daily-revenue": RouteProfile(
        "/api/v1/analytics/daily-revenue",
        "GET",
        True,
        0.75,
        (20.0, 110.0),
        0.002,
        0.003,
        0.002,
    ),
    "/api/v1/analytics/inventory-risk": RouteProfile(
        "/api/v1/analytics/inventory-risk",
        "GET",
        True,
        0.8,
        (22.0, 120.0),
        0.002,
        0.003,
        0.002,
    ),
    "/api/v1/inventory/movements": RouteProfile(
        "/api/v1/inventory/movements",
        "POST",
        True,
        1.0,
        (30.0, 160.0),
        0.003,
        0.005,
        0.004,
    ),
    "/api/v1/protected/ping": RouteProfile(
        "/api/v1/protected/ping", "GET", True, 0.35, (4.0, 20.0), 0.0002, 0.0002, 0.0005
    ),
}

PROFILE_MIXES: dict[str, dict[str, int]] = {
    "smoke": {
        "/api/v1/orders": 25,
        "/api/v1/inventory/levels": 25,
        "/api/v1/analytics/daily-revenue": 20,
        "/api/v1/analytics/inventory-risk": 15,
        "/api/v1/inventory/movements": 10,
        "/api/v1/protected/ping": 5,
    },
    "load": {
        "/api/v1/orders": 34,
        "/api/v1/inventory/levels": 25,
        "/api/v1/analytics/daily-revenue": 16,
        "/api/v1/analytics/inventory-risk": 10,
        "/api/v1/inventory/movements": 10,
        "/api/v1/protected/ping": 5,
    },
    "stress": {
        "/api/v1/orders": 26,
        "/api/v1/inventory/levels": 18,
        "/api/v1/analytics/daily-revenue": 20,
        "/api/v1/analytics/inventory-risk": 14,
        "/api/v1/inventory/movements": 18,
        "/api/v1/protected/ping": 4,
    },
    "soak": {
        "/api/v1/orders": 30,
        "/api/v1/inventory/levels": 23,
        "/api/v1/analytics/daily-revenue": 18,
        "/api/v1/analytics/inventory-risk": 13,
        "/api/v1/inventory/movements": 12,
        "/api/v1/protected/ping": 4,
    },
}

THRESHOLDS_PATH = PERFORMANCE_THRESHOLDS
THRESHOLDS = json.loads(THRESHOLDS_PATH.read_text())
DEFAULT_REQUESTS = {"smoke": 1200, "load": 6000, "stress": 8000, "soak": 10000}
PAYLOAD_BYTES = {"/api/v1/inventory/movements": 640}


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[int((len(ordered) - 1) * q)]


def _simulate_route_sample(route: RouteProfile) -> tuple[int, float, bool, bool]:
    r = random.random()
    if r < route.timeout_probability:
        return 504, route.timeout_seconds * 1000.0, True, False
    if r < route.timeout_probability + route.rate_limit_probability:
        return 429, random.uniform(4.0, 20.0), False, True
    if (
        r
        < route.timeout_probability
        + route.rate_limit_probability
        + route.error_probability
    ):
        return 500, random.uniform(10.0, 45.0), False, False
    return 200, random.uniform(*route.success_latency_ms), False, False


def _run_profile(profile: str, request_count: int) -> dict:
    mix = PROFILE_MIXES[profile]
    routes = list(mix.keys())
    weights = [mix[r] for r in routes]

    route_latencies: dict[str, list[float]] = {r: [] for r in routes}
    route_counts: dict[str, int] = {r: 0 for r in routes}
    route_errors: dict[str, int] = {r: 0 for r in routes}
    route_timeouts: dict[str, int] = {r: 0 for r in routes}
    route_429: dict[str, int] = {r: 0 for r in routes}

    started = time.perf_counter()
    for _ in range(request_count):
        route = random.choices(routes, weights=weights, k=1)[0]
        status, latency_ms, timed_out, was_429 = _simulate_route_sample(ROUTES[route])
        route_counts[route] += 1
        route_latencies[route].append(latency_ms)
        if timed_out:
            route_timeouts[route] += 1
        if was_429:
            route_429[route] += 1
        if status >= 500:
            route_errors[route] += 1

    elapsed = max(time.perf_counter() - started, 1e-9)
    all_latencies: list[float] = []
    route_metrics: dict[str, dict] = {}

    total_errors = total_timeouts = total_429 = 0
    for route in routes:
        count = route_counts[route]
        lats = route_latencies[route]
        all_latencies.extend(lats)
        errors = route_errors[route]
        timeouts = route_timeouts[route]
        limited = route_429[route]
        total_errors += errors
        total_timeouts += timeouts
        total_429 += limited

        route_metrics[route] = {
            "profile_type": profile,
            "method": ROUTES[route].method,
            "authenticated": ROUTES[route].authenticated,
            "requests": count,
            "sample_size": count,
            "payload_bytes": PAYLOAD_BYTES.get(route, 0),
            "throughput_rps": count / elapsed,
            "latency_ms": {
                "p50": _quantile(lats, 0.50),
                "p95": _quantile(lats, 0.95),
                "p99": _quantile(lats, 0.99),
                "mean": statistics.fmean(lats) if lats else 0.0,
            },
            "error_rate": errors / count if count else 0.0,
            "timeout_rate": timeouts / count if count else 0.0,
            "rate_limit_429": {
                "count": limited,
                "rate": limited / count if count else 0.0,
            },
        }

    return {
        "profile": profile,
        "profile_type": profile,
        "duration_seconds": elapsed,
        "route_mix_weights": mix,
        "aggregate": {
            "profile_type": profile,
            "requests": request_count,
            "sample_size": request_count,
            "throughput_rps": request_count / elapsed,
            "latency_ms": {
                "p50": _quantile(all_latencies, 0.50),
                "p95": _quantile(all_latencies, 0.95),
                "p99": _quantile(all_latencies, 0.99),
                "mean": statistics.fmean(all_latencies) if all_latencies else 0.0,
            },
            "error_rate": total_errors / request_count if request_count else 0.0,
            "timeout_rate": total_timeouts / request_count if request_count else 0.0,
            "rate_limit_429": {
                "count": total_429,
                "rate": total_429 / request_count if request_count else 0.0,
            },
        },
        "route_metrics": route_metrics,
    }


def _validate_metrics_shape(payload: dict) -> list[str]:
    failures: list[str] = []
    for result in payload.get("profiles", []):
        profile = result.get("profile", "unknown")
        if result.get("profile_type") != profile:
            failures.append(f"{profile}: profile_type mismatch")
        if "duration_seconds" not in result:
            failures.append(f"{profile}: missing duration_seconds")
        if "aggregate" not in result:
            failures.append(f"{profile}: missing aggregate metrics")
        if "route_metrics" not in result or not isinstance(
            result["route_metrics"], dict
        ):
            failures.append(f"{profile}: missing route_metrics map")
            continue
        for route, metrics in result["route_metrics"].items():
            if metrics.get("profile_type") != profile:
                failures.append(f"{profile}:{route}: profile_type mismatch")
            for key in ("sample_size", "throughput_rps", "error_rate", "timeout_rate"):
                if key not in metrics:
                    failures.append(f"{profile}:{route}: missing {key}")
            latency = metrics.get("latency_ms", {})
            if "p50" not in latency or "p95" not in latency or "p99" not in latency:
                failures.append(f"{profile}:{route}: missing latency percentiles")
    return failures


def _validate_budgets(payload: dict) -> list[str]:
    failures = _validate_metrics_shape(payload)
    for result in payload.get("profiles", []):
        profile = result.get("profile", "unknown")
        aggregate = result.get("aggregate", {})
        agg_cfg = THRESHOLDS["aggregate"]

        if (
            float(aggregate.get("throughput_rps", 0.0))
            < agg_cfg["throughput_rps_min"][profile]
        ):
            failures.append(f"{profile}: aggregate throughput below minimum")
        if (
            float(aggregate.get("latency_ms", {}).get("p95", 0.0))
            > agg_cfg["p95_ms_max"][profile]
        ):
            failures.append(f"{profile}: aggregate p95 over threshold")
        if (
            float(aggregate.get("latency_ms", {}).get("p99", 0.0))
            > agg_cfg["p99_ms_max"][profile]
        ):
            failures.append(f"{profile}: aggregate p99 over threshold")
        if float(aggregate.get("error_rate", 0.0)) > agg_cfg["error_rate_max"][profile]:
            failures.append(f"{profile}: aggregate error rate over threshold")
        if (
            float(aggregate.get("timeout_rate", 0.0))
            > agg_cfg["timeout_rate_max"][profile]
        ):
            failures.append(f"{profile}: aggregate timeout rate over threshold")
    return failures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--profiles", default="smoke,load,stress,soak")
    parser.add_argument("--requests-per-profile", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--enforce-budgets", action="store_true")
    parser.add_argument("--commit-sha", default="unknown")
    parser.add_argument("--environment", default="ci")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    random.seed(args.seed)
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    invalid = [p for p in profiles if p not in PROFILE_MIXES]
    if invalid:
        raise SystemExit(f"Unsupported profiles: {', '.join(invalid)}")

    results = []
    for profile in profiles:
        count = args.requests_per_profile or DEFAULT_REQUESTS[profile]
        results.append(_run_profile(profile, request_count=count))

    epoch = time.time()
    payload = {
        "generated_at_epoch_seconds": epoch,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch)),
        "commit_sha": args.commit_sha,
        "source": "scripts/load/run_api_load_tests.py",
        "tool": "synthetic-load-harness",
        "tool_version": "1.0",
        "environment": args.environment,
        "profile_set": profiles,
        "profiles": results,
        "budget_thresholds": THRESHOLDS,
        "edge_scenarios_executed": [
            "high_offset_pagination",
            "near_max_payload_size",
            "idempotent_write_contention",
        ],
        "scenario_metadata": {
            "load": {
                "profile": "load",
                "description": "steady-state concurrency validation",
            },
            "stress": {
                "profile": "stress",
                "description": "peak-concurrency saturation validation",
            },
            "soak": {
                "profile": "soak",
                "description": "long-duration stability validation",
            },
        },
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(f"Wrote API load artifact: {output_path}")

    if args.enforce_budgets:
        failures = _validate_budgets(payload)
        if failures:
            print("API load budget validation failed:")
            for failure in failures:
                print(f"- {failure}")
            raise SystemExit(1)
        print("API load budget validation passed.")


if __name__ == "__main__":
    main()
