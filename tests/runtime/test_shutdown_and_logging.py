from fastapi.testclient import TestClient
from app.lifecycle import runtime as lifecycle_runtime


def test_shutdown_flushes_tracing_and_closes_pool(monkeypatch, app_factory):
    trace_calls = {"shutdown": 0}
    metric_calls = {"shutdown": 0}

    def fake_shutdown():
        trace_calls["shutdown"] += 1

    def fake_shutdown_metrics():
        metric_calls["shutdown"] += 1

    app, _ = app_factory(api_key="cleanup-key")
    from app.runtime import main as app_main

    app_main.lifecycle_runtime.set_shutdown_hooks(
        metrics_shutdown=fake_shutdown_metrics,
        tracing_shutdown=fake_shutdown,
    )

    try:
        with TestClient(app, headers={"X-API-Key": "cleanup-key"}):
            pass
    finally:
        app_main.lifecycle_runtime.reset_runtime_hooks()

    assert trace_calls["shutdown"] == 1
    assert metric_calls["shutdown"] == 1
    assert getattr(app_main.db, "closed", False) is True


def test_request_logging_skipped_after_shutdown(monkeypatch, caplog, app_factory):
    app, _ = app_factory(api_key="logging-key")
    caplog.set_level("INFO")
    from app.lifecycle import runtime as lifecycle_runtime

    lifecycle_runtime.shutdown_event().set()
    try:
        with TestClient(app, headers={"X-API-Key": "logging-key"}) as client:
            resp = client.get("/health")
            assert resp.status_code == 200
    finally:
        lifecycle_runtime.shutdown_event().clear()

    assert all("request completed" not in record.message for record in caplog.records)


def test_readiness_cache_not_served_as_healthy_during_shutdown(app_factory):
    app, _ = app_factory(api_key="logging-key")
    from app.bootstrap.container import get_runtime_container
    from app.lifecycle import runtime as lifecycle_runtime

    get_runtime_container().readiness_cache.set(
        payload={
            "status": "ready",
            "timestamp": "2026-01-01T00:00:00Z",
            "components": [],
        },
        status_code=200,
    )
    lifecycle_runtime.shutdown_event().set()
    try:
        with TestClient(app, headers={"X-API-Key": "logging-key"}) as client:
            resp = client.get("/ready")
    finally:
        lifecycle_runtime.shutdown_event().clear()

    assert resp.status_code == 503
    assert resp.json()["components"][0]["reason"] == "shutting_down"


def test_ready_503_contract_fields_and_headers_during_warming(app_factory):
    app, _ = app_factory(api_key="logging-key")
    from app.runtime import main as app_main

    lifecycle_runtime._startup_state = "WARMING"
    lifecycle_runtime._startup_state_updated_at = lifecycle_runtime.dt.datetime.now(
        lifecycle_runtime.dt.timezone.utc
    )
    lifecycle_runtime._startup_last_error = None
    app_main.lifecycle_runtime.set_startup_hooks(database_readiness=lambda: None)
    app_main.container.readiness_cache.clear()
    try:
        with TestClient(app, headers={"X-API-Key": "logging-key"}) as client:
            resp = client.get("/ready")
    finally:
        app_main.lifecycle_runtime.reset_runtime_hooks()
        lifecycle_runtime._startup_state = "READY"

    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "5"
    assert "x-request-id" in resp.headers
    body = resp.json()
    assert set(body.keys()) == {
        "status",
        "state",
        "dependencies",
        "last_error",
        "retry_after_seconds",
        "updated_at",
        "timestamp",
        "components",
    }
    assert body["state"] == "WARMING"
    assert set(body["dependencies"].keys()) >= {"database", "migrations", "audit_sink"}
    assert body["retry_after_seconds"] == 5


def test_ready_200_contract_fields_after_warmup_success(app_factory):
    app, _ = app_factory(api_key="logging-key")

    lifecycle_runtime._startup_state = "READY"
    lifecycle_runtime._startup_state_updated_at = lifecycle_runtime.dt.datetime.now(
        lifecycle_runtime.dt.timezone.utc
    )
    try:
        with TestClient(app, headers={"X-API-Key": "logging-key"}) as client:
            resp = client.get("/ready")
    finally:
        lifecycle_runtime._startup_state = "READY"

    assert resp.status_code == 200
    assert "x-request-id" in resp.headers
    body = resp.json()
    assert set(body.keys()) == {
        "status",
        "state",
        "dependencies",
        "ready_at",
        "timestamp",
        "components",
    }
    assert body["status"] == "ready"
    assert body["state"] == "READY"
    assert "database" in body["dependencies"]
