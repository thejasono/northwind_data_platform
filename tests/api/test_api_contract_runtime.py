import json
from contextlib import asynccontextmanager
from importlib import reload
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


def _build_contract_app(
    monkeypatch: pytest.MonkeyPatch, *, bearer_enabled: bool = False
):
    monkeypatch.setenv("API_KEY_SECRET_PATH", "")
    monkeypatch.setenv("API_KEY_TABLE", "")
    monkeypatch.setenv(
        "API_KEYS", json.dumps({"read-key": "read-only", "write-key": "admin"})
    )
    monkeypatch.setenv("API_KEY_HASHES", "")
    monkeypatch.setenv(
        "API_ROLE_SCOPES",
        json.dumps(
            {"admin": ["read", "write"], "read-only": ["read"], "read": ["read"]}
        ),
    )
    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true" if bearer_enabled else "false")
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", "100")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://ignored:ignored@localhost:5432/ignored"
    )

    from app import db as app_database
    from app.core import config as app_config
    from app.lifecycle import runtime as lifecycle_runtime
    from app.runtime import main as app_main

    reload(app_config)
    reload(app_database)
    reload(app_main)

    @asynccontextmanager
    async def _no_lifespan(_app):
        yield

    app_main.app.router.lifespan_context = _no_lifespan
    lifecycle_runtime.shutdown_event().clear()
    lifecycle_runtime._set_startup_state("READY")

    class DummyDb:
        def _get_pool(self):
            return self

        def run_migrations(self):
            return None

        def close(self):
            return None

        def check(self):
            return None

        def list_orders_keyset(self, **_kwargs):
            order = SimpleNamespace(
                order_id=1,
                customer_id=2,
                status="PENDING",
                order_ts="2024-01-01T00:00:00+00:00",
                created_at="2024-01-01T00:00:00+00:00",
                updated_at="2024-01-01T00:00:00+00:00",
                items=[],
            )
            return [order], 1, None, None

    dummy_db = DummyDb()
    from app.core import dependencies as api_dependencies

    app_main.db = dummy_db
    api_dependencies.db = dummy_db
    app_main.app.dependency_overrides[app_main.get_db] = lambda: dummy_db

    return app_main.app, app_main


@pytest.fixture
def contract_app(monkeypatch):
    app, app_main = _build_contract_app(monkeypatch, bearer_enabled=False)
    yield app, app_main
    app_main.app.dependency_overrides.clear()


@pytest.fixture
def contract_app_with_bearer(monkeypatch):
    app, app_main = _build_contract_app(monkeypatch, bearer_enabled=True)
    yield app, app_main
    app_main.app.dependency_overrides.clear()


def _openapi_for(app):

    with TestClient(app) as client:
        return client.get("/openapi.json").json()


def test_openapi_security_schemes_always_include_api_key_and_bearer(contract_app):
    app, _ = contract_app
    schema = _openapi_for(app)

    schemes = schema["components"]["securitySchemes"]
    assert "ApiKeyAuth" in schemes
    assert "BearerAuth" in schemes


def test_openapi_health_and_ready_routes_remain_unauthenticated(contract_app):
    app, _ = contract_app
    schema = _openapi_for(app)

    assert schema["paths"]["/health"]["get"]["security"] == []
    assert schema["paths"]["/ready"]["get"]["security"] == []
    assert schema["paths"]["/health"]["get"]["x-auth-modes"] == []
    assert schema["paths"]["/ready"]["get"]["x-auth-modes"] == []
    assert "x-auth-invariant" in schema["paths"]["/health"]["get"]
    assert "x-auth-invariant" in schema["paths"]["/ready"]["get"]


def test_openapi_protected_routes_include_runtime_auth_mode_metadata(contract_app):
    app, _ = contract_app
    schema = _openapi_for(app)

    operation = schema["paths"]["/api/v1/orders"]["get"]
    assert operation["security"] == [{"ApiKeyAuth": []}]
    assert operation["x-auth-modes"] == ["api_key"]
    assert "no API-key fallback" in operation["x-auth-invariant"]


def test_openapi_protected_routes_include_bearer_when_runtime_enabled(
    contract_app_with_bearer,
):
    app, _ = contract_app_with_bearer
    schema = _openapi_for(app)

    operation = schema["paths"]["/api/v1/orders"]["get"]
    assert operation["security"] == [{"ApiKeyAuth": []}, {"BearerAuth": []}]
    assert operation["x-auth-modes"] == ["api_key", "bearer"]


def test_auth_matrix_enforced_by_route(contract_app):
    app, _ = contract_app
    with TestClient(app) as client:
        missing = client.post("/api/v1/orders", json={})
        insufficient = client.post(
            "/api/v1/orders",
            headers={"X-API-Key": "read-key"},
            json={
                "customer_id": 1,
                "status": "PENDING",
                "items": [{"product_id": 1, "quantity": 1, "unit_price": "1.00"}],
            },
        )

    assert missing.status_code == 401
    assert missing.json()["detail"]["message"] == "Invalid or missing API key."
    assert insufficient.status_code == 403
    assert (
        insufficient.json()["detail"]["message"]
        == "Insufficient scope for requested operation."
    )


def test_pagination_contract_mismatch_returns_standardized_500(
    contract_app, monkeypatch
):
    app, app_main = contract_app

    from app.middleware import contracts

    contracts.set_pagination_validator(
        lambda *_args, **_kwargs: "forced pagination mismatch"
    )

    try:
        with TestClient(app, headers={"X-API-Key": "write-key"}) as client:
            response = client.get("/api/v1/orders")
    finally:
        contracts.reset_pagination_validator()

    assert response.status_code == 500
    body = response.json()
    assert body["detail"]["code"] == "contract_violation"
    assert response.headers["x-request-id"] == body["request_id"]


def test_validate_operational_invariants_rejects_non_positive_values(contract_app):
    _, app_main = contract_app

    with pytest.raises(RuntimeError, match="Invalid operational invariants"):
        app_main.validate_operational_invariants(
            SimpleNamespace(
                migration_timeout_seconds=0,
                rate_limit_window_seconds=30,
                readiness_downstream_timeout_seconds=5,
            )
        )


def test_ready_semantics_healthy_and_unhealthy(contract_app, monkeypatch):
    app, app_main = contract_app

    from app.bootstrap.container import get_runtime_container
    from app.lifecycle import runtime as lifecycle_runtime

    app_main.settings.readiness_downstream_endpoints = ["https://example.invalid/ready"]
    get_runtime_container().readiness_cache.clear()
    monkeypatch.setattr(
        lifecycle_runtime,
        "default_downstream_check",
        lambda *_args: {"component": "downstream_1", "status": "ok"},
    )
    with TestClient(app) as client:
        healthy = client.get("/ready")
    assert healthy.status_code == 200
    assert healthy.headers["x-readiness-cache"] == "miss"
    assert "x-readiness-checked-at" in healthy.headers
    assert "x-readiness-expires-at" in healthy.headers
    healthy_body = healthy.json()
    assert healthy_body["status"] == "ready"
    for component in healthy_body["components"]:
        assert set(component).issubset({"component", "status", "error", "reason"})
        assert {"component", "status"}.issubset(component)

    get_runtime_container().readiness_cache.clear()
    monkeypatch.setattr(
        lifecycle_runtime,
        "default_downstream_check",
        lambda *_args: {
            "component": "downstream_1",
            "status": "unhealthy",
            "error": "dependency_unhealthy",
        },
    )
    with TestClient(app) as client:
        unhealthy = client.get("/ready")

    assert unhealthy.status_code == 503
    assert unhealthy.headers["x-readiness-cache"] == "miss"
    unhealthy_body = unhealthy.json()
    assert unhealthy_body["status"] == "unhealthy"

    get_runtime_container().readiness_cache.clear()
    lifecycle_runtime.shutdown_event().set()
    try:
        with TestClient(app) as client:
            draining = client.get("/ready")
    finally:
        lifecycle_runtime.shutdown_event().clear()

    assert draining.status_code == 503
    assert draining.headers["x-readiness-cache"] == "miss"
    draining_body = draining.json()
    assert draining_body["components"][0]["component"] == "lifecycle"
    assert draining_body["components"][0]["reason"] == "shutting_down"


def test_ready_cache_headers_report_hit_on_cached_response(contract_app, monkeypatch):
    app, app_main = contract_app

    from app.bootstrap.container import get_runtime_container
    from app.lifecycle import runtime as lifecycle_runtime

    app_main.settings.readiness_cache_ttl_seconds = 30.0
    app_main.settings.readiness_downstream_endpoints = ["https://example.invalid/ready"]
    get_runtime_container().readiness_cache.clear()
    monkeypatch.setattr(
        lifecycle_runtime,
        "default_downstream_check",
        lambda *_args: {"component": "downstream_1", "status": "ok"},
    )

    with TestClient(app) as client:
        first = client.get("/ready")
        second = client.get("/ready")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.headers["x-readiness-cache"] == "miss"
    assert second.headers["x-readiness-cache"] == "hit"
    assert second.headers["x-readiness-checked-at"] == first.headers["x-readiness-checked-at"]
    assert second.headers["x-readiness-expires-at"] == first.headers["x-readiness-expires-at"]


def test_contract_endpoint_reflects_runtime_policy(contract_app):
    app, _ = contract_app
    with TestClient(app, headers={"X-API-Key": "write-key"}) as client:
        response = client.get("/api/v1/system/contract")

    assert response.status_code == 200
    body = response.json()
    assert "routes" in body
    assert "invariants" in body
    assert body["routes"]["GET /api/v1/orders"]["pagination"] == "cursor"
    assert body["routes"]["GET /api/v1/inventory/levels"]["pagination"] == "offset"
    assert body["routes"]["GET /api/v1/pipeline/runs"]["pagination"] == "offset"
    assert (
        412 in body["routes"]["PATCH /api/v1/orders/{order_id}"]["allowed_status_codes"]
    )
    assert (
        "precondition_failed"
        in body["routes"]["PATCH /api/v1/orders/{order_id}"]["error_codes"]
    )
    assert body["routes"]["GET /ready"]["allowed_status_codes"] == [200, 503]


def test_route_policy_registry_error_codes_remain_expected():
    from app.contracts.api_contract import ROUTE_POLICY_REGISTRY

    expected_error_codes = {
        "POST /api/v1/orders": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "request_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/orders": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "request_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/orders/{order_id}": {
            "invalid_api_key",
            "insufficient_scope",
            "resource_not_found",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "PATCH /api/v1/orders/{order_id}": {
            "invalid_api_key",
            "insufficient_scope",
            "resource_not_found",
            "request_error",
            "precondition_failed",
            "precondition_required",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "POST /api/v1/inventory/movements": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "request_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/inventory/levels": {
            "invalid_api_key",
            "insufficient_scope",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/protected/ping": {
            "invalid_api_key",
            "insufficient_scope",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/analytics/daily-revenue": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/analytics/cohort-retention": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "request_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/analytics/inventory-risk": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/pipeline/runs": {
            "invalid_api_key",
            "insufficient_scope",
            "validation_error",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /api/v1/system/contract": {
            "invalid_api_key",
            "insufficient_scope",
            "contract_violation",
            "payload_too_large",
            "transport_https_required",
        },
        "GET /ready": {"dependency_unhealthy", "contract_violation"},
    }

    assert set(ROUTE_POLICY_REGISTRY) == set(expected_error_codes)
    assert {
        key: set(policy.error_codes) for key, policy in ROUTE_POLICY_REGISTRY.items()
    } == expected_error_codes
