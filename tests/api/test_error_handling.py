import datetime as dt
from fastapi import HTTPException
from fastapi.testclient import TestClient


def test_http_exception_error_shape(app_factory):
    class ErroringDb:
        def _get_pool(self):
            return self

        def check(self):
            return None

        def run_migrations(self, *args, **kwargs):
            return None

        def close(self):
            return None

        def append_business_mutation_audit_event(self, **kwargs):
            return None

        def create_order(self, **kwargs):
            raise HTTPException(
                status_code=400,
                detail={"code": "request_error", "message": "Invalid status supplied."},
            )

    app, _ = app_factory(api_key="test-suite-key", db_override=ErroringDb())
    payload = {
        "customer_id": 123,
        "status": "NOT_REAL",
        "order_ts": dt.date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "9.99"}],
    }

    with TestClient(app, headers={"X-API-Key": "test-suite-key"}) as client:
        resp = client.post("/api/v1/orders", json=payload)

    assert resp.status_code == 400
    body = resp.json()
    assert "Invalid status" in body["detail"]["message"]
    assert body["request_id"] == resp.headers["X-Request-ID"]
    dt.datetime.fromisoformat(body["timestamp"])


def test_unhandled_exception_is_sanitized(app_factory):
    class ErroringDb:
        def _get_pool(self):
            return self

        def check(self):
            return None

        def run_migrations(self, *args, **kwargs):
            return None

        def close(self):
            return None

        def list_orders_keyset(self, **kwargs):
            raise RuntimeError("database outage")

    app, _ = app_factory(api_key="test-suite-key", db_override=ErroringDb())

    with TestClient(
        app, headers={"X-API-Key": "test-suite-key"}, raise_server_exceptions=False
    ) as client:
        resp = client.get("/api/v1/orders", params={"limit": 1, "offset": 0})

    assert resp.status_code == 500
    body = resp.json()
    assert body["detail"]["message"] == "Internal server error"
    assert body["request_id"] == resp.headers["X-Request-ID"]
    dt.datetime.fromisoformat(body["timestamp"])


def test_create_order_legacy_signature_typeerror_is_sanitized(app_factory):
    class LegacySignatureDb:
        def _get_pool(self):
            return self

        def check(self):
            return None

        def run_migrations(self, *args, **kwargs):
            return None

        def close(self):
            return None

        def create_order(self, *, status, **kwargs):
            return None

    app, _ = app_factory(api_key="test-suite-key", db_override=LegacySignatureDb())
    payload = {
        "customer_id": 123,
        "status": "PAID",
        "order_ts": dt.date.today().isoformat(),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": "9.99"}],
    }

    with TestClient(
        app, headers={"X-API-Key": "test-suite-key"}, raise_server_exceptions=False
    ) as client:
        resp = client.post("/api/v1/orders", json=payload)

    assert resp.status_code == 500
    body = resp.json()
    assert body["detail"]["message"] == "Internal server error"
    assert body["request_id"] == resp.headers["X-Request-ID"]
    dt.datetime.fromisoformat(body["timestamp"])


def test_handled_errors_never_use_raw_fastapi_shape(client, auth_headers):
    response = client.post("/api/v1/orders", json={"foo": "bar"}, headers=auth_headers)

    assert response.status_code == 422
    body = response.json()
    assert set(body.keys()) == {"detail", "request_id", "timestamp"}
    assert body["detail"]["code"] == "validation_error"
    assert body["detail"]["message"] == "Request validation failed."
    assert isinstance(body["detail"]["errors"], list)
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_malformed_json_uses_validation_error_envelope(client, auth_headers):
    response = client.post(
        "/api/v1/orders",
        data='{"customer_id": 1',
        headers={**auth_headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "validation_error"
    assert body["detail"]["message"] == "Request validation failed."
    assert body["request_id"] == response.headers["X-Request-ID"]
