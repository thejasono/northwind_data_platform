from fastapi.testclient import TestClient


class _VersioningDb:
    def _get_pool(self):
        return self

    def check(self):
        return None

    def run_migrations(self, *_args, **_kwargs):
        return None

    def close(self):
        return None

    def get_cohort_retention(self, _cohort_month, **_kwargs):
        return [
            {
                "cohort_month": "2024-01",
                "activity_month": "2024-02",
                "active_customers": 5,
                "orders_placed": 8,
                "revenue": "100.00",
                "retention_rate": 0.8,
            }
        ], 1


def test_versioned_public_routes_are_available(app_factory):
    app, _ = app_factory(api_key="versioning-key", db_override=_VersioningDb())

    with TestClient(app, headers={"X-API-Key": "versioning-key"}) as client:
        resp = client.get("/api/v1/protected/ping")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_root_level_public_aliases_return_404(app_factory):
    app, _ = app_factory(api_key="versioning-key")

    with TestClient(app, headers={"X-API-Key": "versioning-key"}) as client:
        assert client.get("/orders").status_code == 404
        assert client.get("/protected/ping").status_code == 404
        assert client.get("/metrics/daily-revenue").status_code == 404
        assert client.get("/pipeline/runs").status_code == 404


def test_openapi_exposes_versioned_paths_only_for_public_routes(app_factory):
    app, _ = app_factory(api_key="versioning-key")

    with TestClient(app, headers={"X-API-Key": "versioning-key"}) as client:
        schema = client.get("/openapi.json").json()

    paths = schema["paths"]

    assert "/api/v1/orders" in paths
    assert "/api/v1/protected/ping" in paths
    assert "/orders" not in paths
    assert "/protected/ping" not in paths

    # Health/readiness probes are intentionally infra-facing root endpoints,
    # not part of the versioned public API contract.
    assert "/health" in paths
    assert "/ready" in paths


def test_cohort_retention_operation(app_factory):
    app, _ = app_factory(api_key="versioning-key", db_override=_VersioningDb())

    with TestClient(app, headers={"X-API-Key": "versioning-key"}) as client:
        resp = client.get(
            "/api/v1/analytics/cohort-retention", params={"cohort_month": "2024-01"}
        )

    assert resp.status_code == 200
    assert "deprecation" not in resp.headers
    assert "sunset" not in resp.headers
    assert "link" not in resp.headers


def test_openapi_marks_cohort_retention_as_active_operation(app_factory):
    app, _ = app_factory(api_key="versioning-key")

    with TestClient(app, headers={"X-API-Key": "versioning-key"}) as client:
        schema = client.get("/openapi.json").json()

    operation = schema["paths"]["/api/v1/analytics/cohort-retention"]["get"]
    assert operation.get("deprecated") is not True
