from __future__ import annotations

import datetime as dt

from fastapi.testclient import TestClient


class _AnalyticsDb:
    def _get_pool(self):
        return self

    def check(self):
        return None

    def run_migrations(self, *_args, **_kwargs):
        return None

    def close(self):
        return None

    def get_daily_revenue(self, *, date_from, date_to, limit, offset, **_kwargs):
        rows = {
            (date_from + dt.timedelta(days=i)).isoformat(): i + 1
            for i in range((date_to - date_from).days + 1)
        }
        items = list(rows.items())[offset : offset + limit]
        return dict(items), len(rows)

    def get_cohort_retention(self, cohort_month, *, limit, offset, **_kwargs):
        base = dt.datetime.strptime(cohort_month, "%Y-%m").date()
        rows = [
            {
                "cohort_month": base.strftime("%Y-%m"),
                "activity_month": (base + dt.timedelta(days=30 * i)).strftime("%Y-%m"),
                "active_customers": 100 - (i * 10),
                "orders_placed": 200 - (i * 20),
                "revenue": 1000 - (i * 100),
                "retention_rate": round(1 - i * 0.1, 2),
            }
            for i in range(5)
        ]
        return rows[offset : offset + limit], len(rows)

    def get_inventory_risk(self, as_of, *, limit, offset, **_kwargs):
        rows = [
            {
                "product_id": i,
                "as_of": as_of,
                "risk_score": i / 10.0,
                "running_balance": i * 5,
            }
            for i in range(1, 8)
        ]
        return rows[offset : offset + limit], len(rows)

    def recent_pipeline_runs(self, *, limit, offset, sort, **_kwargs):
        rows = [
            {
                "run_id": f"run-{i}",
                "run_date": "2024-01-01",
                "status": "SUCCESS",
                "run_ts": f"2024-01-01T00:00:0{i}Z",
                "started_at": f"2024-01-01T00:00:0{i}Z",
                "finished_at": None,
                "rows_loaded": {"orders": i},
                "row_counts": {"agg_daily_revenue": i},
                "dbt_status": "SUCCESS",
                "error": None,
                "run_duration_ms": 1000,
                "trace_id": None,
                "span_id": None,
            }
            for i in range(1, 6)
        ]
        return rows[offset : offset + limit], len(rows)


def test_daily_revenue_pagination_traversal(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        page1 = client.get(
            "/api/v1/analytics/daily-revenue",
            params={"from": "2024-01-01", "to": "2024-01-05", "limit": 2, "offset": 0},
        )
        page2 = client.get(
            "/api/v1/analytics/daily-revenue",
            params={"from": "2024-01-01", "to": "2024-01-05", "limit": 2, "offset": 2},
        )

    assert page1.status_code == 200
    assert page2.status_code == 200
    assert page1.json()["total_count"] == 5
    assert page1.json()["next"] == 2
    assert page2.json()["prev"] == 0
    combined_dates = [
        r["date"] for r in page1.json()["results"] + page2.json()["results"]
    ]
    assert combined_dates == ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"]


def test_inventory_risk_limit_boundary_validation(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/analytics/inventory-risk",
            params={"as_of": "2024-01-05", "limit": 10000, "offset": 0},
        )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "validation_error"
    assert isinstance(body["detail"]["errors"], list)


def test_cohort_retention_invalid_month_returns_request_error_envelope(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/analytics/cohort-retention",
            params={"cohort_month": "not-a-month", "limit": 5, "offset": 0},
        )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "request_error"


def test_cohort_retention_rejects_full_date_month_format(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/analytics/cohort-retention",
            params={"cohort_month": "2024-01-01", "limit": 5, "offset": 0},
        )

    assert response.status_code == 400
    payload = response.json()
    assert payload["detail"]["message"] == "Invalid cohort_month; expected YYYY-MM"


def test_cohort_retention_valid_sort_is_forwarded(app_factory):
    class SortTrackingDb(_AnalyticsDb):
        last_sort = None

        def get_cohort_retention(self, cohort_month, *, limit, offset, sort, **_kwargs):
            self.last_sort = sort
            return super().get_cohort_retention(
                cohort_month, limit=limit, offset=offset, sort=sort
            )

    db = SortTrackingDb()
    app, _ = app_factory(api_key="page-key", api_key_role="admin", db_override=db)

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/analytics/cohort-retention",
            params={
                "cohort_month": "2024-01",
                "limit": 2,
                "offset": 0,
                "sort": "retention_rate desc",
            },
        )

    assert response.status_code == 200
    assert db.last_sort == "retention_rate desc"


def test_cohort_retention_removed_sort_key_is_rejected(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/analytics/cohort-retention",
            params={
                "cohort_month": "2024-01",
                "limit": 5,
                "offset": 0,
                "sort": "retained_customers desc",
            },
        )

    assert response.status_code == 400
    payload = response.json()
    assert payload["detail"]["code"] == "request_error"


def test_pipeline_runs_valid_sort_is_forwarded(app_factory):
    class SortTrackingDb(_AnalyticsDb):
        last_sort = None

        def recent_pipeline_runs(self, *, limit, offset, sort, **_kwargs):
            self.last_sort = sort
            return super().recent_pipeline_runs(limit=limit, offset=offset, sort=sort)

    db = SortTrackingDb()
    app, _ = app_factory(api_key="page-key", api_key_role="admin", db_override=db)

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/pipeline/runs",
            params={"limit": 2, "offset": 0, "sort": "run_date asc"},
        )

    assert response.status_code == 200
    assert db.last_sort == "run_date asc"


def test_pipeline_runs_invalid_sort_returns_400(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        response = client.get(
            "/api/v1/pipeline/runs",
            params={"limit": 2, "offset": 0, "sort": "bad_sort"},
        )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "request_error"


def test_pipeline_runs_requires_sort_capable_store_method(app_factory):
    class LegacyAnalyticsDb(_AnalyticsDb):
        def recent_pipeline_runs(self, *, limit, offset):
            return [], 0

    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=LegacyAnalyticsDb()
    )

    with TestClient(
        app,
        headers={"X-API-Key": "page-key"},
        raise_server_exceptions=False,
    ) as client:
        response = client.get("/api/v1/pipeline/runs", params={"limit": 2, "offset": 0})

    assert response.status_code == 500


def test_pipeline_runs_openapi_sort_parameter_unchanged(app_factory):
    app, _ = app_factory(
        api_key="page-key", api_key_role="admin", db_override=_AnalyticsDb()
    )

    with TestClient(app, headers={"X-API-Key": "page-key"}) as client:
        openapi = client.get("/openapi.json").json()

    parameters = openapi["paths"]["/api/v1/pipeline/runs"]["get"]["parameters"]
    sort_param = next(param for param in parameters if param["name"] == "sort")
    assert sort_param["in"] == "query"
    assert sort_param["schema"]["default"] == "run_ts"
