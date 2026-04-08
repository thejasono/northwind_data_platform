#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass

import requests


@dataclass
class ApiResult:
    status_code: int
    payload: dict


def fetch_json(session: requests.Session, url: str, *, headers: dict[str, str]) -> ApiResult:
    response = session.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise SystemExit(f"Expected JSON object from {url}, got {type(payload).__name__}")
    return ApiResult(status_code=response.status_code, payload=payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify one authoritative transformed-data API smoke path.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--expected-run-id", required=True)
    parser.add_argument("--expected-run-date", required=True)
    parser.add_argument("--cacert")
    parser.add_argument("--cert")
    parser.add_argument("--key")
    args = parser.parse_args()

    session = requests.Session()
    if args.cert and args.key:
        session.cert = (args.cert, args.key)
    elif args.cert:
        session.cert = args.cert
    if args.cacert:
        session.verify = args.cacert

    headers = {"X-API-Key": args.api_key}
    base_url = args.base_url.rstrip("/")

    pipeline = fetch_json(
        session,
        f"{base_url}/api/v1/pipeline/runs?limit=5&offset=0&sort=run_ts",
        headers=headers,
    )
    results = pipeline.payload.get("results")
    if not isinstance(results, list) or not results:
        raise SystemExit("Pipeline runs endpoint returned no results")
    latest = results[0]
    if latest.get("run_id") != args.expected_run_id:
        raise SystemExit(
            f"Latest pipeline run_id {latest.get('run_id')!r} did not match expected {args.expected_run_id!r}"
        )
    if latest.get("run_date") != args.expected_run_date:
        raise SystemExit(
            f"Latest pipeline run_date {latest.get('run_date')!r} did not match expected {args.expected_run_date!r}"
        )
    if latest.get("status") != "SUCCESS":
        raise SystemExit(f"Latest pipeline status was {latest.get('status')!r}, expected 'SUCCESS'")
    if latest.get("dbt_status") != "SUCCESS":
        raise SystemExit(f"Latest pipeline dbt_status was {latest.get('dbt_status')!r}, expected 'SUCCESS'")

    inventory = fetch_json(
        session,
        f"{base_url}/api/v1/analytics/inventory-risk?as_of={args.expected_run_date}&limit=5&offset=0",
        headers=headers,
    )
    inv_results = inventory.payload.get("results")
    if not isinstance(inv_results, list) or not inv_results:
        raise SystemExit("Inventory-risk endpoint returned no transformed rows for expected run_date")
    first = inv_results[0]
    required_keys = {"product_id", "as_of", "risk_score", "running_balance"}
    missing = sorted(required_keys.difference(first))
    if missing:
        raise SystemExit(f"Inventory-risk payload missing keys: {', '.join(missing)}")
    if first.get("as_of") != args.expected_run_date:
        raise SystemExit(
            f"Inventory-risk freshness marker as_of={first.get('as_of')!r} did not match expected run_date {args.expected_run_date!r}"
        )

    summary = {
        "pipeline_runs_status_code": pipeline.status_code,
        "inventory_risk_status_code": inventory.status_code,
        "verified_run_id": args.expected_run_id,
        "verified_run_date": args.expected_run_date,
        "inventory_result_count": len(inv_results),
        "inventory_first_row": first,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
