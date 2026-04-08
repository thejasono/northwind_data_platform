import sys
from importlib import import_module

from fastapi.testclient import TestClient

from app.lifecycle import runtime


class _StubPool:
    def __init__(self) -> None:
        self.closed = False

    def closeall(self) -> None:
        self.closed = True


def test_shutdown_closes_database_pool(monkeypatch):
    stub_pool = _StubPool()
    monkeypatch.setattr(
        "psycopg2.pool.ThreadedConnectionPool", lambda *_, **__: stub_pool
    )

    sys.modules.pop("app.db", None)
    sys.modules.pop("app.runtime.main", None)

    app_database = import_module("app.db")
    app_main = import_module("app.runtime.main")

    monkeypatch.setattr(app_database.db, "check", lambda: None)
    monkeypatch.setattr(app_database.db, "run_migrations", lambda *args, **kwargs: None)

    with TestClient(app_main.app):
        pass

    assert stub_pool.closed


def test_readiness_payload_returns_503_when_shutdown_event_is_set():
    class _Store:
        def check(self):
            return None

    runtime.shutdown_event().set()
    runtime._readiness_cache.clear()
    try:
        response = runtime.readiness_payload(_Store())
    finally:
        runtime.shutdown_event().clear()

    assert response.status_code == 503
    assert response.body
