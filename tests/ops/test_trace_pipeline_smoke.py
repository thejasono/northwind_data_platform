from __future__ import annotations

import importlib.util
from argparse import Namespace
from pathlib import Path

import pytest

MODULE_PATH = Path("scripts/ops/verify_trace_pipeline_smoke.py")
SPEC = importlib.util.spec_from_file_location("verify_trace_pipeline_smoke", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load module spec for {MODULE_PATH}")
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


class _Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _ApiSession:
    headers: dict[str, str] = {}
    verify = True
    cert = None

    def get(self, url: str, timeout: int = 15) -> _Response:
        if url.endswith("/api/v1/protected/ping"):
            return _Response(200)
        return _Response(404)


def test_main_fails_when_spanmetrics_total_does_not_increase(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        smoke.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            prometheus_url="http://prometheus",
            api_base_url="http://api",
            api_key="test-api-key",
            artifact_dir=str(tmp_path),
            service_name="backend-data-platform-api",
            route="/api/v1/protected/ping",
            error_path="/api/v1/protected/ping/does-not-exist",
            success_requests=2,
            error_requests=1,
            timeout_seconds=1,
            poll_interval_seconds=1,
            ca_file=None,
            cert_file=None,
            key_file=None,
        ),
    )

    def fake_prom_query(_session, _base_url, _query, artifact_path):
        if "http_route=" in _query:
            payload = {"status": "success", "data": {"result": [{"value": [1, "2"]}]}}
        else:
            payload = {"status": "success", "data": {"result": [{"value": [1, "5"]}]}}
        artifact_path.write_text("{}", encoding="utf-8")
        return payload

    sessions = iter([object(), _ApiSession()])
    monkeypatch.setattr(smoke.requests, "Session", lambda: next(sessions))
    monkeypatch.setattr(smoke, "prom_query", fake_prom_query)
    monkeypatch.setattr(smoke.time, "sleep", lambda *_args, **_kwargs: None)

    with pytest.raises(SystemExit, match="traces_spanmetrics_calls_total did not increase"):
        smoke.main()
