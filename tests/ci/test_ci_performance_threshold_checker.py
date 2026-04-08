from __future__ import annotations

import json

from scripts.ci.rules.governance.check_performance_thresholds import _validate


def _base_payload():
    return {
        "generated_at": "2026-02-18T12:00:00Z",
        "commit_sha": "9f2a4d1c",
        "environment": "ci",
        "profile_set": ["smoke"],
        "source": "scripts/load/run_api_load_tests.py",
        "tool": "synthetic-load-harness",
        "tool_version": "1.0",
        "scenario_metadata": {
            "load": {"profile": "load"},
            "stress": {"profile": "stress"},
            "soak": {"profile": "soak"},
        },
        "edge_scenarios_executed": [
            "high_offset_pagination",
            "near_max_payload_size",
            "idempotent_write_contention",
        ],
        "profiles": [
            {
                "profile": "smoke",
                "profile_type": "smoke",
                "aggregate": {
                    "profile_type": "smoke",
                    "sample_size": 1000,
                    "throughput_rps": 2000,
                    "latency_ms": {"p95": 100, "p99": 140},
                    "error_rate": 0.001,
                    "timeout_rate": 0.001,
                },
                "route_metrics": {
                    "/api/v1/orders": {
                        "profile_type": "smoke",
                        "sample_size": 200,
                        "latency_ms": {"p95": 100, "p99": 130},
                        "error_rate": 0.001,
                        "timeout_rate": 0.0,
                    },
                    "/api/v1/inventory/movements": {
                        "profile_type": "smoke",
                        "sample_size": 100,
                        "latency_ms": {"p95": 120, "p99": 160},
                        "error_rate": 0.001,
                        "timeout_rate": 0.001,
                    },
                },
            }
        ],
    }


def _thresholds():
    return {
        "freshness_hours_max": 100000,
        "required_profiles": ["smoke"],
        "required_edge_scenarios": [
            "high_offset_pagination",
            "near_max_payload_size",
            "idempotent_write_contention",
        ],
        "required_route_coverage": ["/api/v1/orders", "/api/v1/inventory/movements"],
        "protected_route_exclusions": ["/api/v1/system/contract"],
        "min_samples_per_profile": {"smoke": 500},
        "min_samples_for_percentiles": {"smoke": 50},
        "aggregate": {
            "throughput_rps_min": {"smoke": 1000},
            "p95_ms_max": {"smoke": 200},
            "p99_ms_max": {"smoke": 300},
            "error_rate_max": {"smoke": 0.01},
            "timeout_rate_max": {"smoke": 0.01},
        },
        "critical_routes": {
            "/api/v1/orders": {
                "p95_ms_max": {"smoke": 150},
                "min_samples": {"smoke": 100},
            },
            "/api/v1/inventory/movements": {
                "timeout_rate_max": {"smoke": 0.01},
                "min_samples": {"smoke": 60},
            },
        },
        "error_rate_masking_guard_max": {"smoke": 0.01},
    }


def test_performance_checker_passes(tmp_path):
    openapi = tmp_path / "openapi.json"
    openapi.write_text(
        json.dumps(
            {
                "paths": {
                    "/api/v1/orders": {"get": {}},
                    "/api/v1/inventory/movements": {"post": {}},
                }
            }
        )
    )
    assert (
        _validate(
            _base_payload(),
            _thresholds(),
            expected_commit_sha="9f2a4d1c",
            openapi_contract=openapi,
        )
        == []
    )


def test_performance_checker_fails_stale_artifact():
    payload = _base_payload()
    payload["generated_at"] = "2020-01-01T00:00:00Z"
    thresholds = _thresholds()
    thresholds["freshness_hours_max"] = 1
    assert _validate(payload, thresholds, expected_commit_sha="9f2a4d1c")


def test_performance_checker_fails_wrong_sha():
    failures = _validate(_base_payload(), _thresholds(), expected_commit_sha="deadbeef")
    assert any("does not match expected" in f for f in failures)


def test_performance_checker_fails_missing_metadata():
    payload = _base_payload()
    payload.pop("scenario_metadata")
    failures = _validate(payload, _thresholds(), expected_commit_sha="9f2a4d1c")
    assert any("scenario_metadata" in f for f in failures)


def test_performance_checker_fails_partial_route_coverage(tmp_path):
    payload = _base_payload()
    payload["profiles"][0]["route_metrics"].pop("/api/v1/inventory/movements")
    openapi = tmp_path / "openapi.json"
    openapi.write_text(
        json.dumps(
            {
                "paths": {
                    "/api/v1/orders": {"get": {}},
                    "/api/v1/inventory/movements": {"post": {}},
                }
            }
        )
    )
    failures = _validate(
        payload, _thresholds(), expected_commit_sha="9f2a4d1c", openapi_contract=openapi
    )
    assert any("missing required route coverage" in f for f in failures)
