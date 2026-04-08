import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from importlib import reload
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
from psycopg2 import sql

from app.auth import APIKeyStore
from app.core.config import Settings
from app.middleware.rate_limit.backends import RateLimitResult


@pytest.fixture
def scoped_app(monkeypatch):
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
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", "100")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://ignored:ignored@localhost:5432/ignored"
    )

    import app.db as app_db
    from app.core import config as app_config
    from app.runtime import main as app_main

    reload(app_config)
    reload(app_db)
    reload(app_main)
    app_main.reset_rate_limits()

    @asynccontextmanager
    async def _no_lifespan(_app):
        yield

    app_main.app.router.lifespan_context = _no_lifespan

    class DummyDb:
        def __init__(self):
            self.movements = []

        def check(self):
            return None

        def add_inventory_movement(self, product_id, movement_ts, delta_qty, reason):
            movement = SimpleNamespace(
                movement_id=len(self.movements) + 1,
                product_id=product_id,
                movement_ts=movement_ts,
                delta_qty=delta_qty,
                reason=reason,
            )
            self.movements.append(movement)
            return movement

        def get_inventory_levels(self):
            return {101: 5, 202: 0}

        def list_inventory_levels(
            self, *, limit, offset, product_id=None, min_quantity=None, **_kwargs
        ):
            rows = [(101, 5), (202, 0)]
            if product_id is not None:
                rows = [row for row in rows if row[0] == product_id]
            if min_quantity is not None:
                rows = [row for row in rows if row[1] >= min_quantity]
            return rows[offset : offset + limit], len(rows)

        def append_business_mutation_audit_event(self, **_kwargs):
            return None

    dummy_db = DummyDb()
    from app.core import dependencies as api_dependencies

    app_main.db = dummy_db
    api_dependencies.db = dummy_db
    app_main.app.dependency_overrides[app_main.get_db] = lambda: dummy_db
    yield app_main.app
    app_main.app.dependency_overrides.clear()


def test_request_without_api_key_is_rejected(app_factory):
    app, _ = app_factory(api_key="secret-key")
    with TestClient(app) as client:
        resp = client.get("/api/v1/protected/ping")
    assert resp.status_code == 401
    body = resp.json()
    assert body["detail"]["message"] == "Invalid or missing API key."
    assert body["request_id"] == resp.headers["x-request-id"]
    assert body["timestamp"]


def test_request_with_bearer_token_succeeds(app_factory, monkeypatch):
    app, _ = app_factory(api_key="bearer-key")

    from app.core import dependencies as api_dependencies
    from app.auth import AuthContext

    monkeypatch.setattr(api_dependencies.settings, "auth_bearer_enabled", True)
    monkeypatch.setattr(
        api_dependencies._bearer_validator,
        "authenticate",
        lambda _token: AuthContext(
            principal_id="bearer-sub",
            principal_type="bearer",
            role="bearer",
            scopes={"read"},
            provided_key="Bearer bearer-key",
        ),
    )

    with TestClient(app, headers={"Authorization": "Bearer bearer-key"}) as client:
        resp = client.get("/api/v1/protected/ping")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.headers["x-request-id"]


def test_rate_limit_blocks_after_threshold(app_factory):
    app, _ = app_factory(api_key="limited-key", max_requests=2, window_seconds=30)
    with TestClient(app, headers={"X-API-Key": "limited-key"}) as client:
        first = client.get("/api/v1/protected/ping")
        second = client.get("/api/v1/protected/ping")
        third = client.get("/api/v1/protected/ping")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["detail"]["message"] == "Rate limit exceeded. Try again later."


def test_rate_limit_uses_client_ip_for_pre_auth_requests(app_factory):
    app, _ = app_factory(api_key="real-key", max_requests=2, window_seconds=30)
    with TestClient(app) as client:
        first = client.get("/api/v1/protected/ping", headers={"X-API-Key": "fake-1"})
        second = client.get(
            "/api/v1/protected/ping", headers={"X-API-Key": "another-fake"}
        )
        third = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer fake-3"}
        )

    assert first.status_code == 401
    assert second.status_code == 401
    assert third.status_code == 429
    assert third.json()["detail"]["message"] == "Rate limit exceeded. Try again later."


def test_rate_limit_uses_bearer_principal_identifier(app_factory):
    app_factory(api_key="unused-key", max_requests=1, window_seconds=30)
    from app.auth import AuthContext
    from app.runtime import main as app_main

    async def _call_next(_request):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=200, content={"ok": True})

    def _make_request(principal_id):
        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/protected/ping",
            "raw_path": b"/api/v1/protected/ping",
            "query_string": b"",
            "headers": [],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }

        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        from fastapi import Request

        request = Request(scope, _receive)
        request.state.auth_context = AuthContext(
            principal_id=principal_id,
            principal_type="bearer",
            role="bearer",
            scopes={"read"},
        )
        return request

    first = asyncio.run(app_main.enforce_rate_limit(_make_request("sub-a"), _call_next))
    second = asyncio.run(app_main.enforce_rate_limit(_make_request("sub-a"), _call_next))

    assert first.status_code == 200
    assert second.status_code == 429


def test_rate_limit_does_not_share_buckets_between_bearer_principals(app_factory):
    app_factory(api_key="unused-key", max_requests=1, window_seconds=30)
    from app.auth import AuthContext
    from app.runtime import main as app_main

    async def _call_next(_request):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=200, content={"ok": True})

    def _make_request(principal_id):
        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/protected/ping",
            "raw_path": b"/api/v1/protected/ping",
            "query_string": b"",
            "headers": [],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }

        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        from fastapi import Request

        request = Request(scope, _receive)
        request.state.auth_context = AuthContext(
            principal_id=principal_id,
            principal_type="bearer",
            role="bearer",
            scopes={"read"},
        )
        return request

    first = asyncio.run(app_main.enforce_rate_limit(_make_request("sub-one"), _call_next))
    second = asyncio.run(app_main.enforce_rate_limit(_make_request("sub-two"), _call_next))

    assert first.status_code == 200
    assert second.status_code == 200


def test_bearer_credentials_are_rejected_when_bearer_mode_disabled(app_factory, monkeypatch):
    app, _ = app_factory(api_key="real-key", max_requests=5, window_seconds=30)

    from app.core import dependencies as api_dependencies

    monkeypatch.setattr(api_dependencies.settings, "auth_bearer_enabled", False)

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer real-key"}
        )

    assert response.status_code == 401
    assert response.json()["detail"]["message"] == (
        "Bearer authentication is disabled. Use X-API-Key credentials."
    )


def test_bearer_disabled_emits_dedicated_audit_reason(caplog, app_factory, monkeypatch):
    import logging

    caplog.set_level(logging.INFO, logger="security_audit")
    app, _ = app_factory(api_key="real-key", max_requests=5, window_seconds=30)

    from app.core import dependencies as api_dependencies

    monkeypatch.setattr(api_dependencies.settings, "auth_bearer_enabled", False)

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer real-key"}
        )

    assert response.status_code == 401
    payloads = [
        rec.__dict__["security_audit"]
        for rec in caplog.records
        if rec.name == "security_audit"
    ]
    assert any(
        payload["reason_code"] == "bearer_disabled"
        and payload["event_type"] == "auth_invalid_key"
        for payload in payloads
    )


def test_invalid_bearer_rate_limit_falls_back_to_anonymous_ip(app_factory, monkeypatch):
    app, _ = app_factory(api_key="unused-key", max_requests=2, window_seconds=30)

    from app.core import dependencies as api_dependencies

    monkeypatch.setattr(api_dependencies.settings, "auth_bearer_enabled", True)

    def _raise_invalid(_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token is inactive.",
        )

    monkeypatch.setattr(api_dependencies._bearer_validator, "authenticate", _raise_invalid)

    with TestClient(app) as client:
        first = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer bad-1"}
        )
        second = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer bad-2"}
        )
        third = client.get(
            "/api/v1/protected/ping", headers={"Authorization": "Bearer bad-3"}
        )

    assert first.status_code == 401
    assert second.status_code == 401
    assert third.status_code == 429
    assert third.json()["detail"]["message"] == "Rate limit exceeded. Try again later."


def test_rate_limit_falls_back_to_anonymous_when_client_is_missing(
    app_factory, monkeypatch
):
    app_factory(api_key="real-key", max_requests=10, window_seconds=30)
    from app.runtime import main as app_main

    seen = {}

    async def _fake_check(identifier, **_kwargs):
        seen["identifier"] = identifier
        return RateLimitResult(allowed=True)

    async def _call_next(_request):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=200, content={"ok": True})

    monkeypatch.setattr(app_main.container.rate_limit_backend, "check", _fake_check)

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/protected/ping",
        "raw_path": b"/api/v1/protected/ping",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
    }

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    from fastapi import Request

    request = Request(scope, _receive)
    response = asyncio.run(app_main.enforce_rate_limit(request, _call_next))

    assert response.status_code == 200
    assert seen["identifier"] == "anonymous"


def test_health_and_ready_bypass_rate_limit(app_factory):
    app, _ = app_factory(api_key="limited-key", max_requests=1, window_seconds=60)
    with TestClient(app, headers={"X-API-Key": "limited-key"}) as client:
        health_responses = [client.get("/health") for _ in range(3)]
        ready_responses = [client.get("/ready") for _ in range(3)]

    assert all(response.status_code != 429 for response in health_responses)
    assert all(response.status_code == 200 for response in health_responses)
    assert all(response.status_code != 429 for response in ready_responses)
    assert all(response.status_code == 200 for response in ready_responses)


def test_rate_limit_expires_identifier_when_it_is_checked_again(
    app_factory, monkeypatch
):
    app, _ = app_factory(
        api_key="key-1",
        max_requests=5,
        window_seconds=30,
        identifier_ttl_seconds=5,
        max_identifiers=10,
    )
    from app.runtime import main as app_main

    monkeypatch.setattr(
        app_main.container.api_key_store,
        "authenticate",
        lambda provided_key: app_main.AuthContext(
            provided_key=provided_key, role="admin", scopes={"read", "write"}
        ),
    )
    now = [0.0]
    monkeypatch.setattr(app_main.time, "monotonic", lambda: now[0])

    with TestClient(app, headers={"X-API-Key": "key-1"}) as client:
        first = client.get("/api/v1/protected/ping")

    assert first.status_code == 200
    assert "key-1" in app_main.container.rate_limit_backend.entries

    now[0] = 40.0
    with TestClient(app, headers={"X-API-Key": "key-2"}) as client:
        second = client.get("/api/v1/protected/ping")

    assert second.status_code == 200
    assert "key-1" in app_main.container.rate_limit_backend.entries
    assert "key-2" in app_main.container.rate_limit_backend.entries

    with TestClient(app, headers={"X-API-Key": "key-1"}) as client:
        third = client.get("/api/v1/protected/ping")

    assert third.status_code == 200
    assert "key-1" in app_main.container.rate_limit_backend.entries


def test_rate_limit_enforces_identifier_cap_with_oldest_last_seen_eviction(
    app_factory, monkeypatch
):
    app, _ = app_factory(
        api_key="key-1",
        max_requests=5,
        window_seconds=60,
        identifier_ttl_seconds=300,
        max_identifiers=2,
    )
    from app.runtime import main as app_main

    monkeypatch.setattr(
        app_main.container.api_key_store,
        "authenticate",
        lambda provided_key: app_main.AuthContext(
            provided_key=provided_key, role="admin", scopes={"read", "write"}
        ),
    )
    now = [0.0]
    monkeypatch.setattr(app_main.time, "monotonic", lambda: now[0])

    with TestClient(app, headers={"X-API-Key": "key-1"}) as client:
        assert client.get("/api/v1/protected/ping").status_code == 200

    now[0] = 1.0
    with TestClient(app, headers={"X-API-Key": "key-2"}) as client:
        assert client.get("/api/v1/protected/ping").status_code == 200

    now[0] = 2.0
    with TestClient(app, headers={"X-API-Key": "key-3"}) as client:
        assert client.get("/api/v1/protected/ping").status_code == 200

    assert set(app_main.container.rate_limit_backend.entries) == {"key-2", "key-3"}


def test_rate_limit_behavior_unchanged_for_single_identifier(app_factory):
    app, _ = app_factory(
        api_key="stable-key",
        max_requests=2,
        window_seconds=30,
        identifier_ttl_seconds=300,
        max_identifiers=100,
    )
    with TestClient(app, headers={"X-API-Key": "stable-key"}) as client:
        first = client.get("/api/v1/protected/ping")
        second = client.get("/api/v1/protected/ping")
        third = client.get("/api/v1/protected/ping")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["detail"]["message"] == "Rate limit exceeded. Try again later."


def test_hashed_api_key_is_accepted(app_factory):
    app, _ = app_factory(api_key="hashed-key", api_key_role="admin", hashed=True)
    with TestClient(app, headers={"X-API-Key": "hashed-key"}) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_api_key_store_known_role_returns_expected_scopes():
    settings = Settings(
        api_keys={"reader-key": "read-only"},
        api_role_scopes={"read-only": ["read"]},
    )
    context = APIKeyStore(settings).authenticate("reader-key")

    assert context is not None
    assert context.role == "read-only"
    assert context.scopes == {"read"}


def test_key_with_unknown_role_is_rejected_as_unauthorized(app_factory, monkeypatch):
    app, _ = app_factory(api_key="orphan-role-key", api_key_role="orphan-role")
    from app.runtime import main as app_main

    monkeypatch.setattr(
        app_main.container.api_key_store.settings,
        "api_role_scopes",
        {"admin": ["read", "write"], "read-only": ["read"]},
    )

    with TestClient(app, headers={"X-API-Key": "orphan-role-key"}) as client:
        resp = client.get("/api/v1/protected/ping")

    assert resp.status_code == 401
    assert resp.json()["detail"]["message"] == "Invalid or missing API key."


def test_regression_valid_read_and_write_roles_still_authorize_correctly(scoped_app):
    with TestClient(scoped_app, headers={"X-API-Key": "read-key"}) as read_client:
        read_resp = read_client.get("/api/v1/protected/ping")

    with TestClient(scoped_app, headers={"X-API-Key": "write-key"}) as write_client:
        write_resp = write_client.get("/api/v1/protected/ping")

    assert read_resp.status_code == 200
    assert write_resp.status_code == 200


def test_database_table_name_with_schema_is_parameterized(monkeypatch):
    settings = Settings(api_key_table="security.api_keys")
    store = APIKeyStore(settings)
    captured = {}

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            captured["query"] = query

        def fetchall(self):
            return []

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def cursor(self, cursor_factory=None):
            return FakeCursor()

    class FakeDb:
        def connection(self):
            return FakeConnection()

    monkeypatch.setattr("app.db.db", FakeDb())
    assert store._load_from_database() == ({}, True, None)
    query = captured["query"]
    assert isinstance(query, sql.Composed)
    identifier = query._wrapped[1]
    assert isinstance(identifier, sql.Identifier)
    assert identifier.strings == ("security", "api_keys")


def test_write_scope_is_enforced(app_factory):
    app, _ = app_factory(api_key="reader-key", api_key_role="read-only")
    body = {
        "customer_id": 1,
        "status": "PAID",
        "order_ts": "2024-01-01T00:00:00",
        "items": [{"product_id": 1, "quantity": 1, "unit_price": 10}],
    }
    with TestClient(app, headers={"X-API-Key": "reader-key"}) as client:
        resp = client.post("/api/v1/orders", json=body)
    assert resp.status_code == 403
    assert (
        resp.json()["detail"]["message"]
        == "Insufficient scope for requested operation."
    )


def test_health_and_ready_are_public(scoped_app):
    with TestClient(scoped_app) as client:
        health = client.get("/health")
        ready = client.get("/ready")
        protected = client.get("/api/v1/protected/ping")

    assert health.status_code == 200
    assert ready.status_code == 200
    assert protected.status_code == 401


def test_ready_returns_503_when_database_check_raises(scoped_app):
    from app.runtime import main as app_main

    class FailingDb:
        def check(self):
            raise RuntimeError("db check failed")

    from app.core import dependencies as api_dependencies

    api_dependencies.db = FailingDb()
    app_main.app.dependency_overrides[app_main.get_db] = lambda: FailingDb()
    app_main.container.readiness_cache.clear()

    with TestClient(scoped_app) as client:
        resp = client.get("/ready")

    body = resp.json()
    assert resp.status_code == 503
    assert body["status"] == "unhealthy"
    assert body["components"][0]["component"] == "database"
    assert body["components"][0]["status"] == "unhealthy"
    assert body["components"][0]["error"] == "dependency_unhealthy"


def test_ready_returns_503_when_running_api_loses_database(scoped_app):
    from app.runtime import main as app_main
    from app.core import dependencies as api_dependencies

    class HealthyDb:
        def check(self):
            return None

    class FailingDb:
        def check(self):
            raise RuntimeError("db check failed")

    healthy_db = HealthyDb()
    failing_db = FailingDb()
    active_db = {"value": healthy_db}

    api_dependencies.db = healthy_db
    app_main.app.dependency_overrides[app_main.get_db] = lambda: active_db["value"]
    app_main.container.readiness_cache.clear()

    with TestClient(scoped_app) as client:
        healthy = client.get("/ready")
        active_db["value"] = failing_db
        api_dependencies.db = failing_db
        app_main.container.readiness_cache.clear()
        unhealthy = client.get("/ready")

    healthy_body = healthy.json()
    unhealthy_body = unhealthy.json()
    assert healthy.status_code == 200
    assert healthy_body["status"] == "ready"
    assert unhealthy.status_code == 503
    assert unhealthy_body["status"] == "unhealthy"
    assert unhealthy_body["components"][0]["component"] == "database"
    assert unhealthy_body["components"][0]["status"] == "unhealthy"
    assert unhealthy_body["components"][0]["error"] == "dependency_unhealthy"


def test_ready_returns_503_when_downstream_endpoint_fails(scoped_app, monkeypatch):
    from app.runtime import main as app_main

    monkeypatch.setattr(
        app_main.settings,
        "readiness_downstream_endpoints",
        ["http://example.internal/ready"],
    )
    from app.lifecycle import runtime as lifecycle_runtime

    monkeypatch.setattr(
        lifecycle_runtime,
        "default_downstream_check",
        lambda component, endpoint: {
            "component": component,
            "status": "unhealthy",
            "error": "dependency_unhealthy",
        },
    )

    with TestClient(scoped_app) as client:
        resp = client.get("/ready")

    body = resp.json()
    assert resp.status_code == 503
    assert body["status"] == "unhealthy"
    assert any(component["status"] == "unhealthy" for component in body["components"])
    assert "example.internal" not in str(body)


def test_ready_returns_200_when_all_components_are_healthy(scoped_app, monkeypatch):
    from app.runtime import main as app_main

    monkeypatch.setattr(
        app_main.settings,
        "readiness_downstream_endpoints",
        ["http://example.internal/ready"],
    )
    from app.lifecycle import runtime as lifecycle_runtime

    monkeypatch.setattr(
        lifecycle_runtime,
        "default_downstream_check",
        lambda component, endpoint: {"component": component, "status": "ok"},
    )

    with TestClient(scoped_app) as client:
        resp = client.get("/ready")

    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "ready"


def test_ready_caches_downstream_checks_for_ttl(scoped_app, monkeypatch):
    from app.runtime import main as app_main

    calls = {"count": 0}
    monkeypatch.setattr(app_main.settings, "readiness_cache_ttl_seconds", 30.0)
    monkeypatch.setattr(
        app_main.settings,
        "readiness_downstream_endpoints",
        ["http://example.internal/ready"],
    )

    def _fake_check(component, endpoint):
        calls["count"] += 1
        return {"component": component, "status": "ok"}

    from app.lifecycle import runtime as lifecycle_runtime

    monkeypatch.setattr(lifecycle_runtime, "default_downstream_check", _fake_check)

    with TestClient(scoped_app) as client:
        first = client.get("/ready")
        second = client.get("/ready")

    assert first.status_code == 200
    assert second.status_code == 200
    assert calls["count"] == 1


def test_read_only_scope_allows_safe_reads(scoped_app):
    with TestClient(scoped_app, headers={"X-API-Key": "read-key"}) as client:
        resp = client.get("/api/v1/inventory/levels")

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
    assert body["results"] == [
        {"product_id": 101, "quantity_on_hand": 5},
        {"product_id": 202, "quantity_on_hand": 0},
    ]


def test_write_scope_required_for_mutations(scoped_app):
    payload = {
        "product_id": 101,
        "movement_ts": "2024-01-01T00:00:00Z",
        "delta_qty": -1,
        "reason": "ADJUSTMENT",
    }
    with TestClient(scoped_app, headers={"X-API-Key": "read-key"}) as client:
        resp = client.post("/api/v1/inventory/movements", json=payload)

    assert resp.status_code == 403
    assert (
        resp.json()["detail"]["message"]
        == "Insufficient scope for requested operation."
    )

    with TestClient(scoped_app, headers={"X-API-Key": "write-key"}) as client:
        success = client.post("/api/v1/inventory/movements", json=payload)

    assert success.status_code == 201
    assert success.json()["product_id"] == 101


def test_rate_limit_blocks_concurrent_requests(app_factory):
    app, _ = app_factory(api_key="burst-key", max_requests=1, window_seconds=60)
    from app.runtime import main as app_main

    app_main.reset_rate_limits()
    with TestClient(app, headers={"X-API-Key": "burst-key"}) as client:

        def _hit(_):
            return client.get("/api/v1/protected/ping").status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_hit, range(2)))

    assert sorted(statuses) == [200, 429]


def test_api_key_store_refreshes_secret_cache(tmp_path, monkeypatch):
    secret_file = tmp_path / "api-keys.json"
    secret_file.write_text(json.dumps({"keys": {"initial-key": "admin"}}))
    settings = Settings(
        api_keys={},
        api_key_hashes={},
        api_key_secret_path=str(secret_file),
        api_key_reload_seconds=0.1,
        api_role_scopes={"admin": ["read", "write"]},
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.time.monotonic", lambda: now[0])

    assert store.authenticate("initial-key") is not None

    secret_file.write_text(json.dumps({"keys": {"rotated-key": "admin"}}))
    now[0] = 1.0

    assert store.authenticate("rotated-key") is not None
    assert store.authenticate("initial-key") is None


def test_api_key_store_transient_db_failure_keeps_existing_cache(monkeypatch):
    settings = Settings(
        api_keys={"stable-key": "admin"},
        api_key_hashes={},
        api_key_reload_seconds=0.1,
        api_key_table="security.api_keys",
        api_role_scopes={"admin": ["read", "write"]},
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.time.monotonic", lambda: now[0])

    assert store.authenticate("stable-key") is not None

    monkeypatch.setattr(
        store,
        "_load_from_database",
        lambda: ({}, False, "transient-db-outage"),
    )
    now[0] = 1.0

    assert store.authenticate("stable-key") is not None


def test_api_key_store_transient_secret_failure_keeps_existing_cache(monkeypatch):
    settings = Settings(
        api_keys={"stable-key": "admin"},
        api_key_hashes={},
        api_key_reload_seconds=0.1,
        api_key_secret_path="/unused/path",
        api_role_scopes={"admin": ["read", "write"]},
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.time.monotonic", lambda: now[0])

    assert store.authenticate("stable-key") is not None

    monkeypatch.setattr(
        store,
        "_load_from_secret_manager",
        lambda: ({}, {}, False, "transient-secret-parse-error"),
    )
    now[0] = 1.0

    assert store.authenticate("stable-key") is not None


def test_api_key_store_empty_refresh_keeps_prior_non_empty_cache(monkeypatch):
    settings = Settings(
        api_keys={"stable-key": "admin"},
        api_key_hashes={},
        api_key_reload_seconds=0.1,
        api_role_scopes={"admin": ["read", "write"]},
    )
    store = APIKeyStore(settings)
    now = [0.0]
    monkeypatch.setattr("app.auth.time.monotonic", lambda: now[0])

    assert store.authenticate("stable-key") is not None

    monkeypatch.setattr(store.settings, "api_keys", {})
    monkeypatch.setattr(store.settings, "api_key_hashes", {})
    monkeypatch.setattr(
        store, "_load_from_secret_manager", lambda: ({}, {}, True, None)
    )
    monkeypatch.setattr(store, "_load_from_database", lambda: ({}, True, None))
    now[0] = 1.0

    assert store.authenticate("stable-key") is not None


def test_api_key_store_detects_any_configured_key_source():
    assert (
        APIKeyStore(Settings(api_keys={"plain": "admin"})).has_configured_key_source()
        is True
    )
    assert (
        APIKeyStore(
            Settings(api_key_hashes={"hash": "admin"})
        ).has_configured_key_source()
        is True
    )
    assert (
        APIKeyStore(
            Settings(api_key_secret_path="/tmp/keys.json")
        ).has_configured_key_source()
        is True
    )
    assert (
        APIKeyStore(
            Settings(api_key_table="security.api_keys")
        ).has_configured_key_source()
        is True
    )
    assert (
        APIKeyStore(
            Settings(
                api_keys={},
                api_key_hashes={},
                api_key_secret_path=None,
                api_key_table=None,
            )
        ).has_configured_key_source()
        is False
    )


def test_ensure_database_ready_allows_non_env_key_sources(monkeypatch):
    from app.bootstrap.container import initialize_runtime_state
    from app.runtime import main as app_main

    calls: list[str] = []
    from app.lifecycle import runtime as lifecycle_runtime
    from app.core import dependencies as api_dependencies

    original_runtime_settings = lifecycle_runtime.settings
    original_runtime_db = lifecycle_runtime.db
    original_api_key_store = api_dependencies._api_key_store
    try:
        initialize_runtime_state(
            app_main.container,
            runtime_settings=SimpleNamespace(
                migration_timeout_seconds=1,
                run_migrations_on_startup=False,
                mutation_audit_required=False,
            ),
            runtime_db=SimpleNamespace(
                _get_pool=lambda: calls.append("pool"),
                run_migrations=lambda: calls.append("migrations"),
                check=lambda: calls.append("check"),
            ),
            api_key_store=SimpleNamespace(has_configured_key_source=lambda: True),
        )

        app_main.ensure_database_ready()

        assert calls == ["pool", "check"]
    finally:
        initialize_runtime_state(
            app_main.container,
            runtime_settings=original_runtime_settings,
            runtime_db=original_runtime_db,
            api_key_store=original_api_key_store,
        )


def test_ensure_database_ready_fails_when_no_key_sources(monkeypatch):
    from app.bootstrap.container import initialize_runtime_state
    from app.runtime import main as app_main

    from app.core import dependencies as api_dependencies

    original_api_key_store = api_dependencies._api_key_store
    try:
        initialize_runtime_state(
            app_main.container,
            api_key_store=SimpleNamespace(has_configured_key_source=lambda: False),
        )

        with pytest.raises(
            RuntimeError, match="At least one API key source must be configured"
        ):
            app_main.ensure_database_ready()
    finally:
        initialize_runtime_state(app_main.container, api_key_store=original_api_key_store)


def test_rate_limit_tier_mapping_enforces_write_tier_threshold(
    monkeypatch, app_factory
):
    app, _ = app_factory(
        api_key="write-tier", api_key_role="admin", max_requests=100, window_seconds=30
    )
    from app.runtime import main as app_main

    app_main.limits_module.settings.rate_limit_role_tiers = {"admin": "write"}
    app_main.limits_module.settings.rate_limit_write_tier_max_requests = 1

    payload = {
        "product_id": 1,
        "movement_ts": "2024-01-01T00:00:00Z",
        "delta_qty": 1,
        "reason": "ADJUSTMENT",
    }

    with TestClient(app, headers={"X-API-Key": "write-tier"}) as client:
        first = client.post("/api/v1/inventory/movements", json=payload)
        second = client.post("/api/v1/inventory/movements", json=payload)

    assert first.status_code == 201
    assert second.status_code == 429
