import pytest
from fastapi.testclient import TestClient


def test_security_headers_added_by_default(app_factory):
    app, _ = app_factory(api_key="sec-key")
    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_cors_headers_when_origin_allowed(monkeypatch, app_factory):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://portal.example.com")
    monkeypatch.setenv("CORS_ALLOW_METHODS", "GET,POST,OPTIONS")
    monkeypatch.setenv("CORS_ALLOW_HEADERS", "Authorization,Content-Type,X-API-Key")
    app, _ = app_factory(api_key="sec-key")

    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.options(
            "/api/v1/protected/ping",
            headers={
                "Origin": "https://portal.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert (
        response.headers["access-control-allow-origin"] == "https://portal.example.com"
    )


def test_forwarding_headers_do_not_override_untrusted_source(monkeypatch, app_factory):
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "10.0.0.9")
    app, _ = app_factory(api_key="sec-key")
    from app.runtime import main as app_main

    app_main.transport_module.settings.trusted_proxy_enabled = True
    app_main.transport_module.settings.trusted_proxy_sources = ["10.0.0.9"]

    seen = {}

    async def _capture(identifier, **_kwargs):
        seen["identifier"] = identifier

        class _Result:
            allowed = True
            retry_after_seconds = 0

        return _Result()

    monkeypatch.setattr(app_main.container.rate_limit_backend, "check", _capture)

    with TestClient(app) as client:
        client.get(
            "/api/v1/protected/ping",
            headers={"X-Forwarded-For": "203.0.113.10", "X-API-Key": "invalid"},
        )

    assert "203.0.113.10" not in seen["identifier"]


def test_proxy_headers_do_not_bypass_auth_or_rate_limit_identifier(
    monkeypatch, app_factory
):
    app, _ = app_factory(api_key="trusted-key", max_requests=100)
    from app.runtime import main as app_main

    seen = {}

    async def _capture(identifier, **_kwargs):
        seen["identifier"] = identifier

        class _Result:
            allowed = True
            retry_after_seconds = 0

        return _Result()

    monkeypatch.setattr(app_main.container.rate_limit_backend, "check", _capture)

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/protected/ping",
            headers={
                "X-Forwarded-For": "203.0.113.10",
                "X-Real-IP": "203.0.113.11",
                "X-API-Key": "invalid",
            },
        )

    assert response.status_code == 401
    assert seen["identifier"].startswith("client:")
    assert "203.0.113.10" not in seen["identifier"]


def test_health_and_ready_public_but_protected_route_requires_auth_even_with_proxy_headers(
    app_factory,
):
    app, _ = app_factory(api_key="stage4-key")

    with TestClient(app) as client:
        health = client.get("/health", headers={"X-Forwarded-For": "203.0.113.12"})
        ready = client.get("/ready", headers={"X-Forwarded-For": "203.0.113.12"})
        protected = client.get(
            "/api/v1/protected/ping",
            headers={"X-Forwarded-For": "203.0.113.12"},
        )

    assert health.status_code == 200
    assert ready.status_code in {200, 503}
    assert protected.status_code == 401


def test_trusted_proxy_disabled_ignores_spoofed_forwarding_headers(
    monkeypatch, app_factory
):
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "false")
    app, _ = app_factory(api_key="stage4-key")
    from app.runtime import main as app_main

    from app.middleware import transport as transport_module

    transport_module.config_module.settings.trusted_proxy_enabled = False

    seen = {}

    async def _capture(identifier, **_kwargs):
        seen["identifier"] = identifier

        class _Result:
            allowed = True
            retry_after_seconds = 0

        return _Result()

    monkeypatch.setattr(app_main.container.rate_limit_backend, "check", _capture)

    with TestClient(app) as client:
        client.get(
            "/api/v1/protected/ping",
            headers={"X-Forwarded-For": "198.51.100.90", "X-API-Key": "invalid"},
        )

    assert "198.51.100.90" not in seen["identifier"]


def test_trusted_proxy_enabled_uses_forwarded_for_from_trusted_source(app_factory):
    app_factory(api_key="stage4-key")
    from types import SimpleNamespace

    from app.middleware import transport as middleware_transport

    middleware_transport.settings.trusted_proxy_enabled = True
    middleware_transport.settings.trusted_proxy_sources = ["203.0.113.0/24"]

    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        url=SimpleNamespace(scheme="http"),
        headers={"X-Forwarded-For": "198.51.100.91, 10.0.0.10"},
    )

    metadata = middleware_transport._resolve_transport_metadata(request)

    assert metadata["trusted_proxy"] == "true"
    assert metadata["client_ip"] == "198.51.100.91"


def test_validate_transport_invariants_rejects_unbounded_sources():
    from types import SimpleNamespace

    from app.lifecycle.runtime import validate_transport_invariants

    config = SimpleNamespace(
        env="production",
        trusted_proxy_enabled=True,
        trusted_proxy_sources=[],
        transport_require_trusted_proxy_sources=True,
        transport_enforce_https=True,
    )

    try:
        validate_transport_invariants(config)
    except RuntimeError as exc:
        assert "TRUSTED_PROXY_SOURCES" in str(exc)
    else:
        raise AssertionError("expected transport invariant failure")


def test_https_required_denies_http_on_non_probe(monkeypatch, app_factory):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    app, _ = app_factory(api_key="sec-key")

    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.get("/api/v1/protected/ping")

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "transport_https_required"


def test_https_required_allows_probe_by_default(monkeypatch, app_factory):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    app, _ = app_factory(api_key="sec-key")

    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.get("/health")

    assert response.status_code == 200


def test_https_required_accepts_trusted_forwarded_proto(monkeypatch, app_factory):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "203.0.113.0/24")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="sec-key")

    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.get(
            "/api/v1/protected/ping",
            headers={"X-Forwarded-Proto": "https"},
        )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "transport_https_required"


def test_https_required_ignores_untrusted_forwarded_proto(monkeypatch, app_factory):
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("RATE_LIMIT_REDIS_DSN", "redis://localhost:6379/0")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("TRANSPORT_ENFORCE_HTTPS", "true")
    monkeypatch.setenv("TRUSTED_PROXY_ENABLED", "true")
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "10.0.0.1")
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("TRANSPORT_HSTS_ENABLED", "true")
    monkeypatch.setenv("IDEMPOTENCY_ENFORCE", "true")
    app, _ = app_factory(api_key="sec-key")

    with TestClient(app, headers={"X-API-Key": "sec-key"}) as client:
        response = client.get(
            "/api/v1/protected/ping",
            headers={"X-Forwarded-Proto": "https"},
        )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "transport_https_required"


def test_trusted_proxy_accepts_exact_ipv4_source(app_factory):
    app_factory(api_key="stage4-key")
    from types import SimpleNamespace

    from app.middleware import transport as middleware_transport

    middleware_transport.settings.trusted_proxy_enabled = True
    middleware_transport.settings.trusted_proxy_sources = ["203.0.113.10/32"]

    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        url=SimpleNamespace(scheme="http"),
        headers={"X-Forwarded-For": "198.51.100.77"},
    )

    metadata = middleware_transport._resolve_transport_metadata(request)

    assert metadata["trusted_proxy"] == "true"
    assert metadata["client_ip"] == "198.51.100.77"


def test_trusted_proxy_accepts_ipv6_cidr_source(app_factory):
    app_factory(api_key="stage4-key")
    from types import SimpleNamespace

    from app.middleware import transport as middleware_transport

    middleware_transport.settings.trusted_proxy_enabled = True
    middleware_transport.settings.trusted_proxy_sources = ["2001:db8::/64"]

    request = SimpleNamespace(
        client=SimpleNamespace(host="2001:db8::1"),
        url=SimpleNamespace(scheme="http"),
        headers={"X-Forwarded-For": "2001:db8:1::25"},
    )

    metadata = middleware_transport._resolve_transport_metadata(request)

    assert metadata["trusted_proxy"] == "true"
    assert metadata["client_ip"] == "2001:db8:1::25"


def test_invalid_trusted_proxy_sources_config_rejected(monkeypatch):
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("API_KEYS", '{"k":"read"}')
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "10.0.0.0/33,not-an-ip")

    with pytest.raises(ValidationError, match="TRUSTED_PROXY_SOURCES entries must be valid"):
        Settings()


def test_trusted_proxy_sources_exact_ips_normalized_to_host_cidrs(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("API_KEYS", '{"k":"read"}')
    monkeypatch.setenv("TRUSTED_PROXY_SOURCES", "203.0.113.10,2001:db8::1")

    parsed = Settings()

    assert parsed.trusted_proxy_sources == ["203.0.113.10/32", "2001:db8::1/128"]
