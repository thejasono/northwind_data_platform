from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.auth.bearer import BearerTokenValidator
from app.auth.models import AuthContext
from app.core.config import Settings


class _DummyStore:
    def __init__(self):
        self.created = 0
        self.idempotency = {}

    def get_idempotency_record(
        self, *, principal_id: str, route: str, idempotency_key: str
    ):
        return self.idempotency.get((principal_id, route, idempotency_key))

    def save_idempotency_record(self, **kwargs):
        from app.db.models import IdempotencyRecord

        self.idempotency[
            (kwargs["principal_id"], kwargs["route"], kwargs["idempotency_key"])
        ] = IdempotencyRecord(
            principal_id=kwargs["principal_id"],
            route=kwargs["route"],
            idempotency_key=kwargs["idempotency_key"],
            request_hash=kwargs["request_hash"],
            status_code=kwargs["status_code"],
            response_payload=kwargs["response_payload"],
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )

    def create_order(self, **_kwargs):
        self.created += 1

        class _Order:
            order_id = 1
            customer_id = 10
            status = "pending"
            order_ts = datetime.now(timezone.utc)
            created_at = datetime.now(timezone.utc)
            updated_at = datetime.now(timezone.utc)
            items = []

        return _Order()


def test_bearer_claim_enforcement_expired():
    settings = Settings(
        auth_bearer_enabled=True,
        auth_bearer_introspection_url="https://idp/introspect",
        auth_bearer_issuer="issuer-a",
        auth_bearer_audience="aud-a",
    )
    validator = BearerTokenValidator(settings)
    with pytest.raises(Exception):
        validator._validate_common_claims({"exp": 1, "iss": "issuer-a", "aud": "aud-a"})


def test_bearer_claim_enforcement_issuer_audience():
    settings = Settings(
        auth_bearer_enabled=True, auth_bearer_issuer="iss", auth_bearer_audience="aud"
    )
    validator = BearerTokenValidator(settings)
    now = int(datetime.now(timezone.utc).timestamp())
    with pytest.raises(Exception):
        validator._validate_common_claims(
            {"exp": now + 300, "iss": "wrong", "aud": "aud"}
        )


def test_openapi_exposes_security_schemes(app_factory, monkeypatch):
    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true")
    app, _ = app_factory(api_key="any-key")
    with TestClient(app, headers={"X-API-Key": "any-key"}) as client:
        schema = client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert "ApiKeyAuth" in schemes
    assert "BearerAuth" in schemes
    assert schema["paths"]["/health"]["get"].get("security") == []


def test_idempotency_hash_changes_with_payload_content():
    from app.core.payload_hash import hash_payload

    assert hash_payload({"customer_id": 10}) != hash_payload({"customer_id": 11})


def test_idempotency_hash_stable_across_key_order_and_scalar_types():
    from app.core.payload_hash import hash_payload

    payload_a = {"b": 2, "a": 1, "c": True, "d": None, "e": 1.5}
    payload_b = {"e": 1.5, "d": None, "c": True, "a": 1, "b": 2}

    assert hash_payload(payload_a) == hash_payload(payload_b)


def test_idempotency_hash_uses_default_str_for_non_json_native_values():
    from app.core.payload_hash import hash_payload

    payload = {"price": Decimal("10.50"), "created_at": datetime(2024, 1, 1, tzinfo=timezone.utc)}

    assert hash_payload(payload) == hash_payload(
        {"price": "10.50", "created_at": "2024-01-01 00:00:00+00:00"}
    )


def test_api_key_and_bearer_coexistence_paths(app_factory, monkeypatch):
    monkeypatch.setenv("AUTH_BEARER_ENABLED", "true")
    app, _ = app_factory(api_key="valid-key")
    from app.core import dependencies as deps

    monkeypatch.setattr(
        deps._bearer_validator,
        "authenticate",
        lambda token: AuthContext(
            principal_id="bearer-sub",
            principal_type="bearer",
            role="bearer",
            scopes={"read", "write"},
            token=token,
        ),
    )

    with TestClient(app, headers={"X-API-Key": "valid-key"}) as client:
        api_key_resp = client.get("/api/v1/protected/ping")
    assert api_key_resp.status_code == 200
