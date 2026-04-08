from __future__ import annotations

import importlib.util
from argparse import Namespace
from pathlib import Path

import pytest

MODULE_PATH = Path("scripts/ops/verify_grafana_dashboards_smoke.py")
SPEC = importlib.util.spec_from_file_location("verify_grafana_dashboards_smoke", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load module spec for {MODULE_PATH}")
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> object:
        return self._payload


class FakeSession:
    def __init__(self, payload: object) -> None:
        self._payload = payload

    def get(self, *_args, **_kwargs) -> FakeResponse:
        return FakeResponse(self._payload)


def test_tempo_trace_count_supports_list_and_mapping_shapes() -> None:
    assert smoke.tempo_trace_count([{"traceID": "1"}, {"traceID": "2"}]) == 2
    assert smoke.tempo_trace_count({"traces": [{"traceID": "1"}]}) == 1
    assert smoke.tempo_trace_count({"data": {"traces": [{"traceID": "1"}, {"traceID": "2"}]}}) == 2


def test_query_prometheus_via_grafana_reads_scalar_vector_value(tmp_path: Path) -> None:
    payload = {
        "status": "success",
        "data": {
            "result": [
                {"value": [1712000000, "7"]},
            ]
        },
    }
    value = smoke.query_prometheus_via_grafana(
        session=FakeSession(payload),
        grafana_url="http://grafana",
        datasource_uid="prometheus",
        query="sum(metric_total)",
        artifact_path=tmp_path / "prom_query.json",
    )

    assert value == 7.0
    assert (tmp_path / "prom_query.json").exists()


def test_main_fails_when_tempo_query_returns_zero_traces(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GRAFANA_ADMIN_USER", "admin")
    monkeypatch.setenv("GRAFANA_ADMIN_PASSWORD", "admin")
    monkeypatch.setattr(
        smoke.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            grafana_url="http://grafana",
            artifact_dir=str(tmp_path),
            dashboard_title="Trace Alerting Overview",
            service_name="backend-data-platform-api",
            prometheus_datasource_uid="prometheus",
            tempo_datasource_uid="tempo",
            prom_query=None,
            grafana_user_env="GRAFANA_ADMIN_USER",
            grafana_password_env="GRAFANA_ADMIN_PASSWORD",
            timeout_seconds=1,
            poll_interval_seconds=1,
            tempo_lookback_seconds=900,
        ),
    )

    def fake_grafana_get(_session, _base_url, endpoint, _artifact_path, params=None):
        if endpoint == "/api/health":
            return {"database": "ok"}
        if endpoint.startswith("/api/datasources/uid/"):
            return {"uid": endpoint.rsplit("/", 1)[-1]}
        if endpoint == "/api/search":
            return [{"title": "Trace Alerting Overview"}]
        if endpoint.endswith("/api/v1/query"):
            return {"status": "success", "data": {"result": [{"value": [1, "3"]}]}}
        if endpoint.endswith("/api/search") or endpoint.endswith("/search"):
            return {"traces": []}
        raise AssertionError(f"unexpected endpoint {endpoint} params={params}")

    monkeypatch.setattr(smoke, "grafana_get", fake_grafana_get)
    monkeypatch.setattr(smoke.time, "sleep", lambda *_args, **_kwargs: None)

    with pytest.raises(SystemExit, match="Tempo datasource returned zero traces"):
        smoke.main()
