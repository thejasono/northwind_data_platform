#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path


if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))

from scripts.ci.lib.paths import PERFORMANCE_THRESHOLDS


_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_VALID_HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _parse_timestamp(payload: dict) -> dt.datetime:
    if "generated_at" in payload:
        return dt.datetime.fromisoformat(
            str(payload["generated_at"]).replace("Z", "+00:00")
        ).astimezone(dt.timezone.utc)
    if "generated_at_epoch_seconds" in payload:
        return dt.datetime.fromtimestamp(
            float(payload["generated_at_epoch_seconds"]), tz=dt.timezone.utc
        )
    raise ValueError("missing generated_at / generated_at_epoch_seconds")


def _protected_routes_from_openapi(
    contract_path: Path, exclude_routes: set[str]
) -> set[str]:
    payload = json.loads(contract_path.read_text(encoding="utf-8"))
    routes: set[str] = set()
    for path, operations in payload.get("paths", {}).items():
        if not isinstance(operations, dict):
            continue
        if not str(path).startswith("/api/v1/"):
            continue
        if path in exclude_routes:
            continue
        if "{" in path:
            continue
        if not any(method in _VALID_HTTP_METHODS for method in operations.keys()):
            continue
        routes.add(path)
    return routes


def _validate_artifact_metadata(payload: dict, thresholds: dict) -> list[str]:
    failures: list[str] = []
    for field in (
        "commit_sha",
        "generated_at",
        "environment",
        "profile_set",
        "source",
        "tool",
        "tool_version",
        "scenario_metadata",
    ):
        if field not in payload:
            failures.append(f"artifact metadata missing required field: {field}")

    scenario_metadata = payload.get("scenario_metadata")
    if isinstance(scenario_metadata, dict):
        missing_scenarios = [
            name for name in ("load", "stress", "soak") if name not in scenario_metadata
        ]
        if missing_scenarios:
            failures.append(
                f"scenario_metadata missing required entries: {', '.join(missing_scenarios)}"
            )
    elif "scenario_metadata" in payload:
        failures.append("artifact scenario_metadata must be an object")

    if payload.get("tool") in {"", None}:
        failures.append("artifact tool missing or empty")
    if payload.get("tool_version") in {"", None}:
        failures.append("artifact tool_version missing or empty")

    profile_set = payload.get("profile_set")
    if isinstance(profile_set, list):
        required_profiles = set(thresholds.get("required_profiles", []))
        if set(profile_set) != required_profiles:
            failures.append("artifact profile_set must match required_profiles exactly")
    elif "profile_set" in payload:
        failures.append("artifact profile_set must be a list")

    if payload.get("environment") in {"", None}:
        failures.append("artifact environment missing or empty")

    if "profiles" not in payload or not isinstance(payload.get("profiles"), list):
        failures.append(
            "artifact must include structured profiles list; ad hoc/manual summaries are rejected"
        )

    return failures


def _validate(
    payload: dict,
    thresholds: dict,
    expected_commit_sha: str | None = None,
    openapi_contract: Path | None = None,
) -> list[str]:
    failures: list[str] = []
    failures.extend(_validate_artifact_metadata(payload, thresholds))

    try:
        generated_at = _parse_timestamp(payload)
    except ValueError as exc:
        failures.append(f"artifact timestamp error: {exc}")
        generated_at = None

    if generated_at is not None:
        age_hours = (
            dt.datetime.now(dt.timezone.utc) - generated_at
        ).total_seconds() / 3600
        if age_hours > float(thresholds.get("freshness_hours_max", 24)):
            failures.append(
                f"stale artifact: {age_hours:.1f}h old > {float(thresholds.get('freshness_hours_max', 24)):.1f}h"
            )

    artifact_sha = str(payload.get("commit_sha", ""))
    if not _COMMIT_SHA_RE.match(artifact_sha):
        failures.append("artifact commit_sha missing or invalid")
    if expected_commit_sha and artifact_sha != expected_commit_sha:
        failures.append(
            f"artifact commit_sha ({artifact_sha}) does not match expected ({expected_commit_sha})"
        )

    required_scenarios = set(thresholds.get("required_edge_scenarios", []))
    seen = set(payload.get("edge_scenarios_executed", []))
    missing = sorted(required_scenarios - seen)
    if missing:
        failures.append(f"Missing required edge scenarios: {', '.join(missing)}")

    results = payload.get("profiles", [])
    results_by_profile = {r.get("profile"): r for r in results if isinstance(r, dict)}
    required_profiles = thresholds.get("required_profiles", [])
    missing_profiles = [p for p in required_profiles if p not in results_by_profile]
    if missing_profiles:
        failures.append(f"missing required profiles: {', '.join(missing_profiles)}")

    agg_cfg = thresholds["aggregate"]
    critical_cfg = thresholds["critical_routes"]
    min_profile_samples = thresholds.get("min_samples_per_profile", {})
    min_percentile_samples = thresholds.get("min_samples_for_percentiles", {})

    covered_routes: set[str] = set()
    for profile, result in results_by_profile.items():
        if result.get("profile_type") != profile:
            failures.append(f"{profile}: profile_type mismatch")

        aggregate = result.get("aggregate", {})
        if aggregate.get("profile_type") != profile:
            failures.append(f"{profile}: aggregate profile_type mismatch")

        sample_size = int(
            aggregate.get("sample_size", aggregate.get("requests", 0) or 0)
        )
        if sample_size < int(min_profile_samples.get(profile, 0)):
            failures.append(f"{profile}: under-sampled aggregate run ({sample_size})")

        if (
            float(aggregate.get("throughput_rps", 0.0))
            < agg_cfg["throughput_rps_min"][profile]
        ):
            failures.append(f"{profile}: throughput below minimum")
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

        error_rate = float(aggregate.get("error_rate", 0.0))
        if error_rate > agg_cfg["error_rate_max"][profile]:
            failures.append(f"{profile}: error rate over threshold")
        if (
            float(aggregate.get("timeout_rate", 0.0))
            > agg_cfg["timeout_rate_max"][profile]
        ):
            failures.append(f"{profile}: timeout rate over threshold")

        masking_guard = thresholds.get("error_rate_masking_guard_max", {}).get(profile)
        if masking_guard is not None and error_rate > float(masking_guard):
            failures.append(
                f"{profile}: high error-rate masking latency risk ({error_rate:.4f} > {float(masking_guard):.4f})"
            )

        route_metrics = result.get("route_metrics", {})
        covered_routes.update(route_metrics.keys())
        for route, rules in critical_cfg.items():
            metrics = route_metrics.get(route)
            if metrics is None:
                failures.append(f"{profile}: missing route metrics for {route}")
                continue
            if metrics.get("profile_type") != profile:
                failures.append(f"{profile}:{route}: profile_type mismatch")

            if "sample_size" not in metrics:
                failures.append(
                    f"{profile}:{route}: sample_size is required for route-level evidence"
                )
            route_samples = int(
                metrics.get("sample_size", metrics.get("requests", 0) or 0)
            )
            if route_samples < int(rules.get("min_samples", {}).get(profile, 0)):
                failures.append(
                    f"{profile}:{route}: under-sampled route ({route_samples})"
                )
            if route_samples < int(min_percentile_samples.get(profile, 0)):
                failures.append(
                    f"{profile}:{route}: sample size ({route_samples}) too small for statistically valid percentiles"
                )

            for name, per_profile in rules.items():
                if name == "min_samples":
                    continue
                if profile not in per_profile:
                    failures.append(
                        f"{profile}:{route}: missing route budget for {name}"
                    )
                    continue
                limit = per_profile[profile]
                if (
                    name == "p95_ms_max"
                    and float(metrics.get("latency_ms", {}).get("p95", 0.0)) > limit
                ):
                    failures.append(f"{profile}:{route}: p95 over threshold")
                if (
                    name == "p99_ms_max"
                    and float(metrics.get("latency_ms", {}).get("p99", 0.0)) > limit
                ):
                    failures.append(f"{profile}:{route}: p99 over threshold")
                if (
                    name == "error_rate_max"
                    and float(metrics.get("error_rate", 0.0)) > limit
                ):
                    failures.append(f"{profile}:{route}: error rate over threshold")
                if (
                    name == "timeout_rate_max"
                    and float(metrics.get("timeout_rate", 0.0)) > limit
                ):
                    failures.append(f"{profile}:{route}: timeout rate over threshold")

        extra_routes = [
            route for route in route_metrics.keys() if route not in critical_cfg
        ]
        if extra_routes:
            failures.append(
                f"{profile}: missing route budgets for {', '.join(sorted(extra_routes))}"
            )

    if openapi_contract is not None:
        exclude_routes = set(thresholds.get("protected_route_exclusions", []))
        protected_routes = _protected_routes_from_openapi(
            openapi_contract, exclude_routes=exclude_routes
        )
        missing_budgets = sorted(protected_routes - set(critical_cfg.keys()))
        if missing_budgets:
            failures.append(
                f"missing route budgets for protected routes: {', '.join(missing_budgets)}"
            )

        required_route_coverage = set(
            thresholds.get("required_route_coverage", protected_routes)
        )
        missing_coverage = sorted(required_route_coverage - covered_routes)
        if missing_coverage:
            failures.append(
                f"missing required route coverage in artifact: {', '.join(missing_coverage)}"
            )

    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--artifact", default="load-artifacts/api-load-baseline-ci.json"
    )
    parser.add_argument(
        "--thresholds", default=str(PERFORMANCE_THRESHOLDS)
    )
    parser.add_argument("--expected-commit-sha", default="")
    parser.add_argument("--openapi-contract", default="")
    args = parser.parse_args()

    artifact_path = Path(args.artifact)
    if not artifact_path.exists():
        if os.getenv("CI", "").lower() == "true" or args.expected_commit_sha:
            print(
                f"Performance threshold check failed: missing artifact {artifact_path}",
                file=sys.stderr,
            )
            return 1
        print(
            f"Performance threshold check skipped in local mode: missing artifact {artifact_path}."
        )
        return 0

    payload = json.loads(artifact_path.read_text())
    thresholds = json.loads(Path(args.thresholds).read_text())
    openapi_contract = Path(args.openapi_contract) if args.openapi_contract else None
    failures = _validate(
        payload,
        thresholds,
        expected_commit_sha=args.expected_commit_sha or None,
        openapi_contract=openapi_contract,
    )
    if failures:
        print("Performance threshold check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("Performance threshold check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
