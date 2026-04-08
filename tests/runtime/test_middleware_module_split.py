from types import SimpleNamespace

from fastapi import status
from fastapi.testclient import TestClient


def test_errors_module_preserves_error_payload_shape():
    from app.middleware import errors

    request = SimpleNamespace(headers={}, client=None, url=SimpleNamespace(scheme="http"))
    payload = errors.error_content(status.HTTP_400_BAD_REQUEST, "bad input", request)

    assert payload["detail"] == {"code": "request_error", "message": "bad input"}
    assert isinstance(payload["request_id"], str)
    assert payload["timestamp"].endswith("+00:00")


def test_contracts_module_validator_contract():
    from app.middleware import contracts

    route_key = "GET /api/v1/orders"
    assert contracts._validate_pagination_payload(None, route_key) is None
    assert "expected object" in contracts._validate_pagination_payload([], route_key)


def test_transport_module_trusted_proxy_resolution(app_factory):
    app_factory(api_key="sec-key")
    from app.middleware import transport

    transport.settings.trusted_proxy_enabled = True
    transport.settings.trusted_proxy_sources = ["203.0.113.10/32"]
    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        url=SimpleNamespace(scheme="http"),
        headers={"X-Forwarded-For": "198.51.100.55", "X-Forwarded-Proto": "https"},
    )

    metadata = transport._resolve_transport_metadata(request)
    assert metadata == {
        "client_ip": "198.51.100.55",
        "scheme": "https",
        "trusted_proxy": "true",
    }


def test_rate_limit_denial_keeps_request_id_from_header(app_factory):
    app, _ = app_factory(api_key="limit-key", max_requests=1)

    with TestClient(app, headers={"X-API-Key": "limit-key", "X-Request-ID": "rid-429"}) as client:
        first = client.get("/api/v1/protected/ping")
        second = client.get("/api/v1/protected/ping")

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["request_id"] == "rid-429"
    assert second.headers["x-request-id"] == "rid-429"


def test_contract_violation_response_keeps_request_id_header(app_factory, monkeypatch):
    from app.contracts.api_contract import RoutePolicy

    app, _ = app_factory(api_key="write-key")
    monkeypatch.setattr(
        "app.middleware.contracts.get_policy_for_method_path",
        lambda *_args, **_kwargs: RoutePolicy(
            required_scope="read",
            allowed_status_codes=frozenset({201}),
            error_codes=frozenset({"request_error"}),
            pagination="none",
        ),
    )

    with TestClient(app, headers={"X-API-Key": "write-key", "X-Request-ID": "rid-500"}) as client:
        response = client.get("/api/v1/protected/ping")

    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "contract_violation"
    assert response.json()["request_id"] == "rid-500"
    assert response.headers["x-request-id"] == "rid-500"


def test_http_facade_module_removed():
    import importlib.util

    assert importlib.util.find_spec("app.middleware.http") is None


def test_middleware_package_export_surface():
    from app import middleware

    for name in (
        "contracts",
        "errors",
        "limits",
        "request_context",
        "transport",
        "add_request_id",
        "enforce_rate_limit",
        "enforce_request_size_limit",
        "enforce_route_contract",
        "add_transport_security_headers",
        "enforce_transport_policy",
        "error_content",
        "error_response",
        "set_rate_limit_backend",
        "reset_rate_limits",
    ):
        assert hasattr(middleware, name)
