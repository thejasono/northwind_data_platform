from __future__ import annotations

import datetime as dt

import pytest
from fastapi import HTTPException

from app.auth.models import AuthContext
from app.db.repositories.customer_scope import (
    enforce_global_customer_derived_read_access,
)
from app.db.repositories.orders import OrdersRepository


class _NoDbCore:
    def _execute_with_retry(self, operation):
        return operation()


@pytest.fixture
def repository() -> OrdersRepository:
    return OrdersRepository(_NoDbCore())


def _sample_order_payload():
    return {
        "customer_id": 10,
        "order_status": "PENDING",
        "order_ts": dt.datetime.now(dt.timezone.utc),
        "items": [{"product_id": 1, "quantity": 1, "unit_price": 10}],
    }


def test_unconstrained_external_principal_denied_on_customer_bound_create(repository):
    external = AuthContext(
        principal_id="external-sub",
        principal_type="bearer",
        role="bearer",
        scopes={"write"},
        allowed_customer_ids=None,
    )

    with pytest.raises(HTTPException) as exc:
        repository.create_order(auth_context=external, **_sample_order_payload())

    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "insufficient_scope"


def test_constrained_principal_allows_only_listed_customers(repository):
    constrained = AuthContext(
        principal_id="client-1",
        principal_type="bearer",
        role="bearer",
        scopes={"read"},
        allowed_customer_ids={10},
    )

    repository._enforce_customer_access(
        auth_context=constrained,
        customer_id=10,
        route="/api/v1/orders",
        action="read",
    )

    with pytest.raises(HTTPException) as denied:
        repository._enforce_customer_access(
            auth_context=constrained,
            customer_id=11,
            route="/api/v1/orders",
            action="read",
        )

    assert denied.value.status_code == 403


def test_privileged_internal_principal_can_access_unconstrained(repository):
    internal = AuthContext(
        principal_id="svc-internal",
        principal_type="api_key",
        role="internal",
        scopes={"read", "write"},
        allowed_customer_ids=None,
    )

    repository._enforce_customer_access(
        auth_context=internal,
        customer_id=999,
        route="/api/v1/orders",
        action="read",
    )


def test_global_customer_derived_endpoint_denies_constrained_external_principal():
    constrained = AuthContext(
        principal_id="tenant-client",
        principal_type="bearer",
        role="bearer",
        scopes={"read"},
        allowed_customer_ids={1},
    )

    with pytest.raises(HTTPException) as denied:
        enforce_global_customer_derived_read_access(
            auth_context=constrained,
            route="/api/v1/analytics/daily-revenue",
            action="read",
        )

    assert denied.value.status_code == 403
    assert denied.value.detail["code"] == "insufficient_scope"


def test_global_customer_derived_endpoint_denies_unconstrained_external_principal():
    unconstrained = AuthContext(
        principal_id="external",
        principal_type="bearer",
        role="bearer",
        scopes={"read"},
        allowed_customer_ids=None,
    )

    with pytest.raises(HTTPException) as denied:
        enforce_global_customer_derived_read_access(
            auth_context=unconstrained,
            route="/api/v1/inventory/levels",
            action="read",
        )

    assert denied.value.status_code == 403
    assert denied.value.detail["code"] == "insufficient_scope"


def test_global_customer_derived_endpoint_allows_privileged_internal_principal():
    privileged = AuthContext(
        principal_id="svc-internal",
        principal_type="api_key",
        role="internal",
        scopes={"read"},
        allowed_customer_ids=None,
    )

    enforce_global_customer_derived_read_access(
        auth_context=privileged,
        route="/api/v1/analytics/inventory-risk",
        action="read",
    )


def test_scoped_customer_access_denies_missing_auth_context(repository):
    with pytest.raises(HTTPException) as denied:
        repository._enforce_customer_access(
            auth_context=None,
            customer_id=10,
            route="/api/v1/orders",
            action="read",
        )

    assert denied.value.status_code == 403
    assert denied.value.detail == {
        "code": "insufficient_scope",
        "message": "Authenticated tenant context is required.",
    }


def test_global_customer_derived_endpoint_denies_missing_auth_context_with_auditable_reason(
    monkeypatch,
):
    from app.db.repositories import customer_scope

    seen = {}

    def _capture(event_type, **kwargs):
        seen["reason_code"] = kwargs.get("reason_code")
        seen["outcome"] = kwargs.get("outcome")

    monkeypatch.setattr(customer_scope, "emit_security_audit_event", _capture)

    with pytest.raises(HTTPException) as denied:
        enforce_global_customer_derived_read_access(
            auth_context=None,
            route="/api/v1/analytics/daily-revenue",
            action="read",
        )

    assert denied.value.status_code == 403
    assert denied.value.detail == {
        "code": "insufficient_scope",
        "message": "Authenticated tenant context is required.",
    }
    assert seen == {
        "reason_code": "customer_scope_missing_context_denied",
        "outcome": "deny",
    }
