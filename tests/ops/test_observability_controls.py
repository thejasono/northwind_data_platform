import asyncio
import logging

import pytest
from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

from app.core.dependencies import require_api_key
from app.lifecycle import runtime as runtime_module
from app.middleware import limits as limits_module
from app.runtime import main as app_main


def test_auth_failure_records_metric(monkeypatch):
    seen = []

    def fake_record(reason: str, route: str):
        seen.append((reason, route))

    monkeypatch.setattr("app.core.dependencies.record_auth_failure", fake_record)

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/orders",
        "raw_path": b"/api/v1/orders",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
    }

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(scope, _receive)

    dependency = require_api_key("read")
    with pytest.raises(HTTPException):
        asyncio.run(dependency(request, None, None))

    assert seen == [("missing_or_invalid_credentials", "/api/v1/orders")]


def test_rate_limit_denial_logs_event(monkeypatch, caplog):
    class Denied:
        allowed = False
        retry_after_seconds = 3

    async def fake_check(_identifier, **_kwargs):
        return Denied()

    async def call_next(_request):
        return JSONResponse(status_code=200, content={"ok": True})

    monkeypatch.setattr(app_main.container.rate_limit_backend, "check", fake_check)

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/orders",
        "raw_path": b"/api/v1/orders",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
    }

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(scope, _receive)

    caplog.set_level(logging.WARNING)
    response = asyncio.run(limits_module.enforce_rate_limit(request, call_next))

    assert response.status_code == 429
    assert any(record.message == "rate_limit_denied" for record in caplog.records)


def test_readiness_failure_records_metrics(monkeypatch):
    seen = []

    def fake_readiness(component: str, error: str):
        seen.append(("readiness", component, error))

    def fake_dependency(component: str, operation: str):
        seen.append(("dependency", component, operation))

    class BrokenStore:
        def check(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(runtime_module, "record_readiness_failure", fake_readiness)
    monkeypatch.setattr(runtime_module, "record_dependency_failure", fake_dependency)
    runtime_module._readiness_cache.clear()
    runtime_module._startup_state = "READY"
    runtime_module.shutdown_event().clear()

    payload = runtime_module.readiness_payload(
        BrokenStore(),
        downstream_check=lambda *_: {"component": "downstream_1", "status": "ok"},
    )

    assert isinstance(payload, JSONResponse)
    assert any(event[0] == "readiness" and event[1] == "database" for event in seen)
    assert any(event[0] == "dependency" and event[1] == "database" for event in seen)
