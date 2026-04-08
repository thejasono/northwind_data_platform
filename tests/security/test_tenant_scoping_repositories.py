from __future__ import annotations

import datetime as dt

import pytest
from fastapi import HTTPException

from app.auth.models import AuthContext
from app.db.repositories.analytics import AnalyticsRepository
from app.db.repositories.inventory import InventoryRepository


class _Cursor:
    def __init__(self):
        self._rows = []
        self._one = [0]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=None):
        q = str(query)
        if "COUNT" in q:
            self._one = [0] if "total_count" not in q else {"total_count": 0}
        elif "agg_inventory_risk" in q:
            self._rows = []
        else:
            self._rows = []

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._rows


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self, *args, **kwargs):
        return _Cursor()


class _Core:
    analytics_schema = "analytics"

    def connection(self):
        return _Conn()

    def _execute_with_retry(self, operation):
        return operation()


def test_inventory_levels_denies_missing_auth_context():
    repository = InventoryRepository(_Core())

    with pytest.raises(HTTPException) as denied:
        repository.list_inventory_levels(limit=10, offset=0, auth_context=None)

    assert denied.value.status_code == 403
    assert denied.value.detail == {
        "code": "insufficient_scope",
        "message": "Authenticated tenant context is required.",
    }


def test_inventory_levels_denies_unconstrained_external_principal():
    repository = InventoryRepository(_Core())
    principal = AuthContext(
        principal_id="external-1",
        principal_type="bearer",
        role="bearer",
        scopes={"read"},
        allowed_customer_ids=None,
    )

    with pytest.raises(HTTPException) as denied:
        repository.list_inventory_levels(limit=10, offset=0, auth_context=principal)

    assert denied.value.status_code == 403


def test_inventory_levels_allows_internal_principal():
    repository = InventoryRepository(_Core())
    principal = AuthContext(
        principal_id="svc",
        principal_type="api_key",
        role="internal",
        scopes={"read"},
        allowed_customer_ids=None,
    )

    rows, total = repository.list_inventory_levels(
        limit=10, offset=0, auth_context=principal
    )
    assert rows == []
    assert total == 0


def test_analytics_daily_revenue_denies_constrained_external_principal():
    repository = AnalyticsRepository(_Core())
    principal = AuthContext(
        principal_id="external-2",
        principal_type="bearer",
        role="bearer",
        scopes={"read"},
        allowed_customer_ids={1, 2},
    )

    with pytest.raises(HTTPException) as denied:
        repository.get_daily_revenue(
            date_from=dt.date(2024, 1, 1),
            date_to=dt.date(2024, 1, 10),
            limit=5,
            offset=0,
            auth_context=principal,
        )

    assert denied.value.status_code == 403


def test_analytics_inventory_risk_allows_internal_principal():
    repository = AnalyticsRepository(_Core())
    principal = AuthContext(
        principal_id="svc",
        principal_type="api_key",
        role="internal",
        scopes={"read"},
        allowed_customer_ids=None,
    )

    rows, total = repository.get_inventory_risk(
        dt.date(2024, 1, 10),
        limit=10,
        offset=0,
        auth_context=principal,
    )

    assert rows == []
    assert total == 0
