#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import requests
import yaml


def prom_query(session: requests.Session, base_url: str, query: str, artifact: Path) -> dict:
    response = session.get(f"{base_url.rstrip('/')}/api/v1/query", params={"query": query}, timeout=30)
    response.raise_for_status()
    payload = response.json()
    artifact.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    if payload.get("status") != "success":
        raise SystemExit(f"Prometheus query failed: {query}")
    return payload


def prom_query_until_result(
    session: requests.Session,
    base_url: str,
    query: str,
    artifact: Path,
    *,
    timeout_seconds: int = 60,
    poll_interval_seconds: int = 2,
) -> dict:
    deadline = time.monotonic() + timeout_seconds
    last_payload: dict = {}
    while True:
        last_payload = prom_query(session, base_url, query, artifact)
        if last_payload.get("data", {}).get("result"):
            return last_payload
        if time.monotonic() >= deadline:
            return last_payload
        time.sleep(poll_interval_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify production observability and alert routing for the core pipeline.")
    parser.add_argument("--prometheus-url", required=True)
    parser.add_argument("--alertmanager-url", required=True)
    parser.add_argument("--expected-run-id", required=True)
    parser.add_argument("--expected-run-date", required=True)
    parser.add_argument("--expected-receivers", required=True)
    parser.add_argument("--artifact-dir", required=True)
    args = parser.parse_args()

    artifact_dir = Path(args.artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    ready_prom = session.get(f"{args.prometheus_url.rstrip('/')}/-/ready", timeout=15)
    ready_prom.raise_for_status()
    (artifact_dir / "prometheus_ready.txt").write_text(ready_prom.text, encoding="utf-8")

    ready_alert = session.get(f"{args.alertmanager_url.rstrip('/')}/-/ready", timeout=15)
    ready_alert.raise_for_status()
    (artifact_dir / "alertmanager_ready.txt").write_text(ready_alert.text, encoding="utf-8")

    targets = session.get(f"{args.prometheus_url.rstrip('/')}/api/v1/targets", timeout=30)
    targets.raise_for_status()
    targets_payload = targets.json()
    (artifact_dir / "prometheus_targets.json").write_text(json.dumps(targets_payload, indent=2, sort_keys=True), encoding="utf-8")
    active_targets = targets_payload.get("data", {}).get("activeTargets", [])
    jobs_up = {target.get("labels", {}).get("job") for target in active_targets if target.get("health") == "up"}
    for job in {"prometheus", "alertmanager", "node_exporter", "postgres_exporter", "redis_exporter", "otel_collector"}:
        if job not in jobs_up:
            raise SystemExit(f"Prometheus target job {job!r} was not healthy/up")

    prom_query(
        session,
        args.prometheus_url,
        'up{job=~"prometheus|alertmanager|node_exporter|postgres_exporter|redis_exporter|otel_collector"}',
        artifact_dir / "up_core_targets.json",
    )
    ingest_query = f'northwind_pipeline_ingest_last_success{{run_id="{args.expected_run_id}",run_date="{args.expected_run_date}"}}'
    dbt_query = f'northwind_pipeline_dbt_last_success{{run_id="{args.expected_run_id}",run_date="{args.expected_run_date}"}}'
    ingest = prom_query_until_result(
        session,
        args.prometheus_url,
        ingest_query,
        artifact_dir / "pipeline_ingest_metric.json",
    )
    dbt = prom_query_until_result(
        session,
        args.prometheus_url,
        dbt_query,
        artifact_dir / "pipeline_dbt_metric.json",
    )
    if not ingest.get("data", {}).get("result"):
        raise SystemExit("Missing durable ingestion success metric in Prometheus")
    if not dbt.get("data", {}).get("result"):
        raise SystemExit("Missing durable dbt success metric in Prometheus")

    alert_status = session.get(f"{args.alertmanager_url.rstrip('/')}/api/v2/status", timeout=30)
    alert_status.raise_for_status()
    alert_payload = alert_status.json()
    (artifact_dir / "alertmanager_status.json").write_text(json.dumps(alert_payload, indent=2, sort_keys=True), encoding="utf-8")
    config_text = session.get(f"{args.alertmanager_url.rstrip('/')}/api/v2/status", timeout=30).text
    (artifact_dir / "alertmanager_status_raw.txt").write_text(config_text, encoding="utf-8")

    receivers = {item.strip() for item in args.expected_receivers.split(",") if item.strip()}
    discovered = {
        receiver.get("name")
        for receiver in alert_payload.get("config", {}).get("receivers", [])
        if isinstance(receiver, dict)
    }
    if not discovered:
        rendered_config = alert_payload.get("config", {}).get("original")
        if isinstance(rendered_config, str) and rendered_config.strip():
            parsed = yaml.safe_load(rendered_config) or {}
            discovered = {
                receiver.get("name")
                for receiver in parsed.get("receivers", [])
                if isinstance(receiver, dict)
            }
    missing = sorted(receivers.difference(discovered))
    if missing:
        raise SystemExit(f"Missing expected Alertmanager receivers: {', '.join(missing)}")

    summary = {
        "prometheus_jobs_up": sorted(jobs_up),
        "expected_run_id": args.expected_run_id,
        "expected_run_date": args.expected_run_date,
        "expected_receivers": sorted(receivers),
        "discovered_receivers": sorted(discovered),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
