from fastapi.testclient import TestClient


def test_request_size_limit_returns_413_with_standardized_shape(
    monkeypatch, app_factory
):
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("MAX_REQUEST_BYTES", "10")
    app, _ = app_factory(api_key="size-key")

    with TestClient(app, headers={"X-API-Key": "size-key"}) as client:
        response = client.post(
            "/api/v1/orders",
            data=b"x" * 64,
            headers={
                "Content-Type": "application/json",
                "X-API-Key": "size-key",
                "Content-Length": "64",
            },
        )

    assert response.status_code == 413
    payload = response.json()
    assert payload["detail"]["code"] == "payload_too_large"
    assert payload["request_id"] == response.headers["x-request-id"]
    assert payload["timestamp"]


def test_request_size_limit_handles_missing_content_length(monkeypatch, app_factory):
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("MAX_REQUEST_BYTES", "8")
    app, _ = app_factory(api_key="size-key")

    with TestClient(app, headers={"X-API-Key": "size-key"}) as client:
        response = client.post(
            "/api/v1/orders",
            content=b"1234567890",
            headers={
                "X-API-Key": "size-key",
                "Transfer-Encoding": "chunked",
                "Content-Type": "application/octet-stream",
            },
        )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "payload_too_large"


def test_health_and_ready_ignored_by_request_size_limit(monkeypatch, app_factory):
    monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("MAX_REQUEST_BYTES", "1")
    app, _ = app_factory(api_key="size-key")

    with TestClient(app, headers={"X-API-Key": "size-key"}) as client:
        health = client.get("/health")
        ready = client.get("/ready")

    assert health.status_code == 200
    assert ready.status_code == 200
