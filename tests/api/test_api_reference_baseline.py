from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db import PostgresDatabase


class _ContractDb:
    def _get_pool(self):
        return self

    def check(self):
        return None

    def run_migrations(self, *args, **kwargs):
        return None

    def close(self):
        return None

    def recent_pipeline_runs(self, *, limit: int, offset: int, sort: str = "run_ts"):
        assert limit >= 1
        assert offset >= 0
        assert sort == "run_ts"
        return [], 0

    def add_inventory_movement(self, **kwargs):
        raise AssertionError("should not be called when scope check fails")

    def list_inventory_levels(
        self, *, limit: int, offset: int, product_id=None, min_quantity=None, **_kwargs
    ):
        rows = [(10, 3), (20, 7), (30, 1)]
        if product_id is not None:
            rows = [row for row in rows if row[0] == product_id]
        if min_quantity is not None:
            rows = [row for row in rows if row[1] >= min_quantity]
        return rows[offset : offset + limit], len(rows)

    def get_daily_revenue(self, *, date_from, date_to, limit, offset, **_kwargs):
        rows = {
            date_from.isoformat(): 10,
            date_to.isoformat(): 20,
        }
        items = list(rows.items())[offset : offset + limit]
        return dict(items), len(rows)

    def get_cohort_retention(self, cohort_month, *, limit, offset, **_kwargs):
        rows = [
            {
                "cohort_month": cohort_month,
                "activity_month": cohort_month,
                "active_customers": 10,
                "orders_placed": 20,
                "revenue": "30.50",
                "retention_rate": 0.8,
            }
        ]
        return rows[offset : offset + limit], len(rows)

    def get_inventory_risk(self, as_of, *, limit, offset, **_kwargs):
        rows = [
            {"product_id": 10, "as_of": as_of, "risk_score": 0.1, "running_balance": 5},
            {"product_id": 11, "as_of": as_of, "risk_score": 0.2, "running_balance": 7},
        ]
        return rows[offset : offset + limit], len(rows)


class _ReadyDbHealthy:
    def _get_pool(self):
        return self

    def check(self):
        return None

    def run_migrations(self, *args, **kwargs):
        return None

    def close(self):
        return None


class _ReadyDbUnhealthy(_ReadyDbHealthy):
    def check(self):
        raise RuntimeError("db down")


def test_openapi_contains_main_reference_routes(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        paths = client.get("/openapi.json").json()["paths"]

    expected = {
        "/health",
        "/ready",
        "/api/v1/protected/ping",
        "/api/v1/orders",
        "/api/v1/orders/{order_id}",
        "/api/v1/inventory/movements",
        "/api/v1/inventory/levels",
        "/api/v1/analytics/daily-revenue",
        "/api/v1/analytics/cohort-retention",
        "/api/v1/analytics/inventory-risk",
        "/api/v1/pipeline/runs",
    }
    assert expected.issubset(paths.keys())


def test_pipeline_runs_pagination_contract_shape(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        resp = client.get("/api/v1/pipeline/runs", params={"limit": 20, "offset": 0})

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {
        "results",
        "limit",
        "offset",
        "total_count",
        "next",
        "prev",
        "next_cursor",
        "prev_cursor",
    }
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert body["total_count"] == 0
    assert body["next"] is None
    assert body["prev"] is None
    assert isinstance(body["results"], list)


def test_cohort_retention_contract_shape_and_sort_behavior(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        resp = client.get(
            "/api/v1/analytics/cohort-retention",
            params={
                "cohort_month": "2024-01",
                "limit": 20,
                "offset": 0,
                "sort": "retention_rate desc",
            },
        )
        invalid_sort = client.get(
            "/api/v1/analytics/cohort-retention",
            params={
                "cohort_month": "2024-01",
                "limit": 20,
                "offset": 0,
                "sort": "retained_customers desc",
            },
        )

    assert resp.status_code == 200
    row = resp.json()["results"][0]
    assert set(row.keys()) == {
        "cohort_month",
        "activity_month",
        "active_customers",
        "orders_placed",
        "revenue",
        "retention_rate",
    }
    assert "retained_customers" not in row
    assert invalid_sort.status_code == 400


def test_error_shape_includes_request_id_and_timestamp_for_unauthorized(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app) as client:
        resp = client.get("/api/v1/protected/ping")

    assert resp.status_code == 401
    payload = resp.json()
    assert payload["detail"]["message"] == "Invalid or missing API key."
    assert payload["request_id"] == resp.headers["x-request-id"]
    assert payload["timestamp"]


def test_authz_matrix_write_endpoint_returns_403_for_read_scope(app_factory):
    app, _ = app_factory(
        api_key="read-key", api_key_role="read-only", db_override=_ContractDb()
    )

    with TestClient(app, headers={"X-API-Key": "read-key"}) as client:
        resp = client.post(
            "/api/v1/inventory/movements",
            json={
                "product_id": 1,
                "movement_ts": "2024-01-01T00:00:00Z",
                "delta_qty": 2,
                "reason": "ADJUSTMENT",
            },
        )

    assert resp.status_code == 403
    assert (
        resp.json()["detail"]["message"]
        == "Insufficient scope for requested operation."
    )


def test_authz_matrix_write_endpoint_returns_401_for_invalid_key(app_factory):
    app, _ = app_factory(api_key="valid-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "wrong-key"}) as client:
        resp = client.post(
            "/api/v1/inventory/movements",
            json={
                "product_id": 1,
                "movement_ts": "2024-01-01T00:00:00Z",
                "delta_qty": 2,
                "reason": "ADJUSTMENT",
            },
        )

    assert resp.status_code == 401


def test_ready_semantics_healthy_returns_200(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ReadyDbHealthy())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        response = client.get("/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["components"][0]["component"] == "database"
    assert body["components"][0]["status"] == "ok"


def test_ready_semantics_db_failure_returns_503(app_factory, monkeypatch):
    app, _ = app_factory(api_key="ref-key", db_override=_ReadyDbUnhealthy())

    from app.runtime import main as app_main

    app_main.lifecycle_runtime.set_startup_hooks(database_readiness=lambda: None)

    try:
        with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
            response = client.get("/ready")
    finally:
        app_main.lifecycle_runtime.reset_runtime_hooks()

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unhealthy"
    assert body["state"] in {"INIT", "WARMING", "FAILED"}
    assert body["components"][0]["component"] == "lifecycle"
    assert body["retry_after_seconds"] == 5


def test_ready_semantics_drain_returns_503_with_lifecycle_reason(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ReadyDbHealthy())
    from app.bootstrap.container import get_runtime_container
    from app.lifecycle import runtime as lifecycle_runtime

    lifecycle_runtime.shutdown_event().set()
    get_runtime_container().readiness_cache.clear()
    try:
        with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
            response = client.get("/ready")
    finally:
        lifecycle_runtime.shutdown_event().clear()

    assert response.status_code == 503
    body = response.json()
    assert body["components"][0]["component"] == "lifecycle"
    assert body["components"][0]["reason"] == "shutting_down"


def test_operational_defaults_for_retries_and_timeouts():
    db = PostgresDatabase("postgresql://demo:demo@localhost:5432/demo")
    assert db.max_retries == 3
    assert db.retry_backoff_seconds == 0.1
    assert db.circuit_breaker_threshold == 5
    assert db.circuit_breaker_reset_seconds == 30
    assert db.healthcheck_cache_ttl_seconds == 5

    local_settings = Settings(env="local")
    assert local_settings.migration_timeout_seconds == 60


def test_reference_doc_contains_authz_and_operational_sections():
    with open("docs/domains/api/api_reference_baseline.md", "r", encoding="utf-8") as handle:
        content = handle.read()

    required_phrases = [
        "Endpoint contract snapshot",
        "AuthZ matrix",
        "Operational invariants",
        "X-Request-ID",
        "MIGRATION_TIMEOUT_SECONDS=60",
    ]
    for phrase in required_phrases:
        assert phrase in content

    assert "/api/v1/orders" in content
    assert "/api/v1/pipeline/runs" in content


def test_inventory_levels_pagination_contract_shape(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        resp = client.get(
            "/api/v1/inventory/levels",
            params={"limit": 2, "offset": 0, "min_quantity": 2},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {
        "results",
        "limit",
        "offset",
        "total_count",
        "next",
        "prev",
        "next_cursor",
        "prev_cursor",
    }
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert body["total_count"] == 2
    assert body["next"] is None
    assert body["prev"] is None
    assert body["results"][0]["product_id"] == 10


def test_openapi_includes_platform_and_business_routes(app_factory):
    app, _ = app_factory(api_key="ref-key", db_override=_ContractDb())

    with TestClient(app, headers={"X-API-Key": "ref-key"}) as client:
        paths = client.get("/openapi.json").json()["paths"]

    assert "/health" in paths
    assert "/ready" in paths
    assert "/api/v1/protected/ping" in paths
    assert "/api/v1/system/contract" in paths
    assert "/api/v1/orders" in paths
    assert "/api/v1/inventory/movements" in paths
