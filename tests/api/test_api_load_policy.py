from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

MODULE_PATH = Path("scripts/load/run_api_load_tests.py")
spec = importlib.util.spec_from_file_location("run_api_load_tests", MODULE_PATH)
run_api_load_tests = importlib.util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
sys.modules[spec.name] = run_api_load_tests
spec.loader.exec_module(run_api_load_tests)


def test_budget_validator_rejects_missing_route_level_metrics():
    payload = {
        "profiles": [
            {
                "profile": "load",
                "aggregate": {
                    "throughput_rps": 2500,
                    "latency_ms": {"p95": 100, "p99": 150},
                    "error_rate": 0.0,
                    "timeout_rate": 0.0,
                },
            }
        ]
    }

    failures = run_api_load_tests._validate_budgets(payload)

    assert any("missing route_metrics map" in failure for failure in failures)


def test_budget_validator_requires_critical_route_thresholds():
    payload = {
        "profiles": [
            {
                "profile": "load",
                "aggregate": {
                    "throughput_rps": 2500,
                    "latency_ms": {"p95": 100, "p99": 150},
                    "error_rate": 0.0,
                    "timeout_rate": 0.0,
                },
                "route_metrics": {
                    "/api/v1/orders": {
                        "latency_ms": {"p95": 200, "p99": 220},
                        "error_rate": 0.03,
                        "timeout_rate": 0.0,
                        "throughput_rps": 500,
                        "rate_limit_429": {"count": 0, "rate": 0.0},
                    },
                    "/api/v1/inventory/movements": {
                        "latency_ms": {"p95": 100, "p99": 150},
                        "error_rate": 0.0,
                        "timeout_rate": 0.0,
                        "throughput_rps": 300,
                        "rate_limit_429": {"count": 0, "rate": 0.0},
                    },
                    "/api/v1/analytics/daily-revenue": {
                        "latency_ms": {"p95": 120, "p99": 400},
                        "error_rate": 0.0,
                        "timeout_rate": 0.0,
                        "throughput_rps": 300,
                        "rate_limit_429": {"count": 0, "rate": 0.0},
                    },
                },
            }
        ]
    }

    failures = run_api_load_tests._validate_budgets(payload)

    assert any("/api/v1/orders" in failure for failure in failures)
    assert any("/api/v1/analytics/daily-revenue" in failure for failure in failures)
