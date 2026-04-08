#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import requests


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def grafana_get(
    session: requests.Session,
    base_url: str,
    endpoint: str,
    artifact_path: Path,
    params: dict[str, Any] | None = None,
) -> Any:
    response = session.get(
        f"{base_url.rstrip('/')}{endpoint}",
        params=params,
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    write_json(artifact_path, payload)
    return payload


def query_prometheus_via_grafana(
    session: requests.Session,
    grafana_url: str,
    datasource_uid: str,
    query: str,
    artifact_path: Path,
) -> float:
    payload = grafana_get(
        session,
        grafana_url,
        f"/api/datasources/proxy/uid/{datasource_uid}/api/v1/query",
        artifact_path,
        params={"query": query},
    )
    if payload.get("status") != "success":
        raise SystemExit(f"Grafana Prometheus query failed: {query}")

    values: list[float] = []
    for result in payload.get("data", {}).get("result", []):
        value = result.get("value")
        if isinstance(value, list) and len(value) >= 2:
            try:
                values.append(float(value[1]))
            except (TypeError, ValueError):
                continue
    return max(values) if values else 0.0


def tempo_trace_count(payload: Any) -> int:
    if isinstance(payload, list):
        return len(payload)
    if not isinstance(payload, dict):
        return 0

    for key in ("traces", "results", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return len(value)
        if isinstance(value, dict):
            nested = value.get("traces")
            if isinstance(nested, list):
                return len(nested)
    return 0


def query_tempo_via_grafana(
    session: requests.Session,
    grafana_url: str,
    datasource_uid: str,
    service_name: str,
    lookback_seconds: int,
    artifact_path: Path,
) -> int:
    now = int(time.time())
    params = {
        "tags": f"service.name={service_name}",
        "minDuration": "0ms",
        "limit": "20",
        "start": str(now - max(lookback_seconds, 60)),
        "end": str(now),
    }

    last_error: Exception | None = None
    candidates = (
        f"/api/datasources/proxy/uid/{datasource_uid}/api/search",
        f"/api/datasources/proxy/uid/{datasource_uid}/search",
    )

    for endpoint in candidates:
        try:
            payload = grafana_get(session, grafana_url, endpoint, artifact_path, params=params)
            return tempo_trace_count(payload)
        except requests.HTTPError as exc:
            last_error = exc
            continue

    if last_error is not None:
        raise SystemExit(f"Grafana Tempo query failed: {last_error}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Smoke-check Grafana dashboards and datasource visibility for metrics + traces."
    )
    parser.add_argument("--grafana-url", required=True)
    parser.add_argument("--artifact-dir", required=True)
    parser.add_argument("--dashboard-title", default="Trace Alerting Overview")
    parser.add_argument("--service-name", default="backend-data-platform-api")
    parser.add_argument("--prometheus-datasource-uid", default="prometheus")
    parser.add_argument("--tempo-datasource-uid", default="tempo")
    parser.add_argument("--prom-query")
    parser.add_argument("--grafana-user-env", default="GRAFANA_ADMIN_USER")
    parser.add_argument("--grafana-password-env", default="GRAFANA_ADMIN_PASSWORD")
    parser.add_argument("--timeout-seconds", type=int, default=90)
    parser.add_argument("--poll-interval-seconds", type=int, default=5)
    parser.add_argument("--tempo-lookback-seconds", type=int, default=900)
    args = parser.parse_args()

    artifact_dir = Path(args.artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    prom_query = args.prom_query or (
        'sum(traces_spanmetrics_calls_total'
        f'{{service_name="{args.service_name}",span_kind="SPAN_KIND_SERVER"}})'
    )

    import os

    username = os.getenv(args.grafana_user_env, "")
    password = os.getenv(args.grafana_password_env, "")
    if not username or not password:
        raise SystemExit(
            "Grafana smoke failed: missing Grafana credentials in environment "
            f"({args.grafana_user_env}, {args.grafana_password_env})."
        )

    session = requests.Session()
    session.auth = (username, password)
    session.headers.update({"Accept": "application/json"})

    health = grafana_get(
        session,
        args.grafana_url,
        "/api/health",
        artifact_dir / "grafana_health.json",
    )
    if str(health.get("database", "")).lower() != "ok":
        raise SystemExit("Grafana smoke failed: Grafana API is up but database status is not ok.")

    grafana_get(
        session,
        args.grafana_url,
        f"/api/datasources/uid/{args.prometheus_datasource_uid}",
        artifact_dir / "grafana_prometheus_datasource.json",
    )
    grafana_get(
        session,
        args.grafana_url,
        f"/api/datasources/uid/{args.tempo_datasource_uid}",
        artifact_dir / "grafana_tempo_datasource.json",
    )

    dashboards = grafana_get(
        session,
        args.grafana_url,
        "/api/search",
        artifact_dir / "grafana_dashboard_search.json",
        params={"query": args.dashboard_title, "type": "dash-db"},
    )
    if not any(
        isinstance(item, dict) and item.get("title") == args.dashboard_title
        for item in dashboards if isinstance(dashboards, list)
    ):
        raise SystemExit(
            "Grafana smoke failed: expected dashboard title "
            f"{args.dashboard_title!r} not found via Grafana search API."
        )

    deadline = time.time() + max(args.timeout_seconds, 1)
    prom_value = 0.0
    tempo_traces = 0

    while time.time() <= deadline:
        prom_value = query_prometheus_via_grafana(
            session,
            args.grafana_url,
            args.prometheus_datasource_uid,
            prom_query,
            artifact_dir / "grafana_prometheus_query.json",
        )
        tempo_traces = query_tempo_via_grafana(
            session,
            args.grafana_url,
            args.tempo_datasource_uid,
            args.service_name,
            args.tempo_lookback_seconds,
            artifact_dir / "grafana_tempo_search.json",
        )
        if prom_value > 0 and tempo_traces > 0:
            break
        time.sleep(max(args.poll_interval_seconds, 1))

    summary = {
        "dashboard_title": args.dashboard_title,
        "service_name": args.service_name,
        "prom_query": prom_query,
        "prom_query_value": prom_value,
        "tempo_trace_count": tempo_traces,
    }
    write_json(artifact_dir / "grafana_dashboard_smoke_summary.json", summary)

    if prom_value <= 0:
        raise SystemExit(
            "Grafana smoke failed: Prometheus datasource query returned no positive spanmetrics value."
        )
    if tempo_traces <= 0:
        raise SystemExit(
            "Grafana smoke failed: Tempo datasource returned zero traces for the configured service."
        )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
