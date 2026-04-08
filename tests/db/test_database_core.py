import contextlib
import time

import pytest
from psycopg2 import OperationalError

from app.db.core import DatabaseCore


def test_database_core_check_opens_and_resets_circuit_breaker(monkeypatch):
    core = DatabaseCore(
        "postgresql://example",
        circuit_breaker_threshold=2,
        circuit_breaker_reset_seconds=1,
        healthcheck_cache_ttl_seconds=0,
        max_retries=1,
    )
    base_time = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: base_time[0])

    health_attempts = {"count": 0}

    @contextlib.contextmanager
    def always_fail_connection():
        health_attempts["count"] += 1
        raise OperationalError("simulated connection drop")
        yield

    monkeypatch.setattr(core, "connection", always_fail_connection)

    with pytest.raises(OperationalError):
        core.check()
    with pytest.raises(OperationalError):
        core.check()
    with pytest.raises(RuntimeError):
        core.check()
    assert health_attempts["count"] == 2

    base_time[0] += 2

    @contextlib.contextmanager
    def healthy_connection():
        class _Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, *args, **kwargs):
                return None

        class _Conn:
            def cursor(self, *args, **kwargs):
                return _Cursor()

        yield _Conn()

    monkeypatch.setattr(core, "connection", healthy_connection)
    core.check()
    assert core._consecutive_failures == 0
