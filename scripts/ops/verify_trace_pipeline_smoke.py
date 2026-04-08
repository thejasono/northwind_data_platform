#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import requests


def prom_query(session: requests.Session, base_url: str, query: str, artifact_path: Path) -> dict[str, Any]:
    response = session.get(
        f"{base_url.rstrip('/')}/api/v1/query",
        params={"query": query},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    artifact_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    if payload.get("status") != "success":
        raise SystemExit(f"Prometheus query failed: {query}")
    return payload


def prom_scalar(payload: dict[str, Any]) -> float:
    results = payload.get("data", {}).get("result", [])
    if not results:
        return 0.0
    try:
        return float(results[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0.0


def prom_has_results(payload: dict[str, Any]) -> bool:
    return bool(payload.get("data", {}).get("result", []))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Smoke-check that traces are flowing via spanmetrics and visible in Prometheus."
    )
    parser.add_argument("--prometheus-url", required=True)
    parser.add_argument("--api-base-url", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--artifact-dir", required=True)
    parser.add_argument("--service-name", default="backend-data-platform-api")
    parser.add_argument("--route", default="/api/v1/protected/ping")
    parser.add_argument("--error-path", default="/api/v1/protected/ping/does-not-exist")
    parser.add_argument("--success-requests", type=int, default=20)
    parser.add_argument("--error-requests", type=int, default=10)
    parser.add_argument("--timeout-seconds", type=int, default=90)
    parser.add_argument("--poll-interval-seconds", type=int, default=5)
    parser.add_argument("--ca-file")
    parser.add_argument("--cert-file")
    parser.add_argument("--key-file")
    args = parser.parse_args()

    artifact_dir = Path(args.artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)

    verify_value: bool | str = args.ca_file if args.ca_file else True
    cert_value: str | tuple[str, str] | None = None
    if args.cert_file and args.key_file:
        cert_value = (args.cert_file, args.key_file)
    elif args.cert_file:
        cert_value = args.cert_file

    prom_session = requests.Session()
    api_session = requests.Session()
    if cert_value is not None:
        api_session.cert = cert_value
    api_session.verify = verify_value
    api_session.headers.update({"X-API-Key": args.api_key})

    total_query = "sum(traces_spanmetrics_calls_total)"
    route_query = (
        'sum(traces_spanmetrics_calls_total'
        f'{{service_name="{args.service_name}",span_kind="SPAN_KIND_SERVER",http_route="{args.route}"}})'
    )

    before_total_payload = prom_query(
        prom_session,
        args.prometheus_url,
        total_query,
        artifact_dir / "prometheus_trace_calls_total_before.json",
    )
    before_route_payload = prom_query(
        prom_session,
        args.prometheus_url,
        route_query,
        artifact_dir / "prometheus_trace_route_calls_before.json",
    )
    before_total = prom_scalar(before_total_payload)
    before_route = prom_scalar(before_route_payload)
    before_route_has_results = prom_has_results(before_route_payload)

    success_codes: list[int] = []
    error_codes: list[int] = []
    ping_url = f"{args.api_base_url.rstrip('/')}{args.route}"
    error_url = f"{args.api_base_url.rstrip('/')}{args.error_path}"

    for _ in range(max(args.success_requests, 0)):
        try:
            response = api_session.get(ping_url, timeout=15)
            success_codes.append(response.status_code)
        except requests.RequestException:
            success_codes.append(0)

    for _ in range(max(args.error_requests, 0)):
        try:
            response = api_session.get(error_url, timeout=15)
            error_codes.append(response.status_code)
        except requests.RequestException:
            error_codes.append(0)

    if not any(code == 200 for code in success_codes):
        raise SystemExit(
            "Trace smoke failed: no successful protected ping responses were observed while generating traffic."
        )

    deadline = time.time() + max(args.timeout_seconds, 1)
    after_total = before_total
    after_route = before_route
    after_total_payload: dict[str, Any] = {}
    after_route_payload: dict[str, Any] = {}
    after_route_has_results = False

    while time.time() <= deadline:
        after_total_payload = prom_query(
            prom_session,
            args.prometheus_url,
            total_query,
            artifact_dir / "prometheus_trace_calls_total_after.json",
        )
        after_route_payload = prom_query(
            prom_session,
            args.prometheus_url,
            route_query,
            artifact_dir / "prometheus_trace_route_calls_after.json",
        )
        after_total = prom_scalar(after_total_payload)
        after_route = prom_scalar(after_route_payload)
        after_route_has_results = prom_has_results(after_route_payload)
        if after_total > before_total:
            break
        time.sleep(max(args.poll_interval_seconds, 1))

    summary = {
        "service_name": args.service_name,
        "route": args.route,
        "before_total_calls": before_total,
        "after_total_calls": after_total,
        "before_route_calls": before_route,
        "after_route_calls": after_route,
        "successful_ping_count": sum(1 for code in success_codes if code == 200),
        "non_success_ping_count": sum(1 for code in success_codes if code != 200),
        "error_path_requests": len(error_codes),
    }
    (artifact_dir / "trace_pipeline_smoke_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    if after_total <= before_total:
        raise SystemExit(
            "Trace smoke failed: traces_spanmetrics_calls_total did not increase."
        )
    if (before_route_has_results or after_route_has_results) and after_route <= before_route:
        raise SystemExit(
            "Trace smoke failed: route-level spanmetrics counter did not increase for /api/v1/protected/ping."
        )

    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
