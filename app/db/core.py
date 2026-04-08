from __future__ import annotations

import contextlib
import time
from typing import Optional

from psycopg2 import InterfaceError, OperationalError
from psycopg2 import errors as pg_errors
from psycopg2 import pool

from app.core import config as config_module


class DatabaseCore:
    def __init__(
        self,
        dsn: str,
        *,
        raw_schema: str = "raw",
        analytics_schema: str = "analytics",
        pool_min: int = 1,
        pool_max: int = 10,
        max_retries: Optional[int] = None,
        retry_backoff_seconds: Optional[float] = None,
        circuit_breaker_threshold: Optional[int] = None,
        circuit_breaker_reset_seconds: Optional[int] = None,
        healthcheck_cache_ttl_seconds: Optional[float] = None,
    ) -> None:
        self.dsn = dsn
        self.raw_schema = raw_schema
        self.analytics_schema = analytics_schema
        self.pool_min = pool_min
        self.pool_max = pool_max
        self.pool: pool.ThreadedConnectionPool | None = None

        self.max_retries = max_retries if max_retries is not None else 3
        self.retry_backoff_seconds = (
            retry_backoff_seconds if retry_backoff_seconds is not None else 0.1
        )
        self.circuit_breaker_threshold = (
            circuit_breaker_threshold if circuit_breaker_threshold is not None else 5
        )
        self.circuit_breaker_reset_seconds = (
            circuit_breaker_reset_seconds
            if circuit_breaker_reset_seconds is not None
            else 30
        )
        self.healthcheck_cache_ttl_seconds = (
            healthcheck_cache_ttl_seconds
            if healthcheck_cache_ttl_seconds is not None
            else 5
        )

        self._circuit_open_until: float | None = None
        self._health_cache_timestamp: float | None = None
        self._health_cache_error: Exception | None = None
        self._consecutive_failures = 0
        self._closed = False
        self._migrated = False

    def _get_pool(self) -> pool.ThreadedConnectionPool:
        if self._closed:
            raise RuntimeError("Database pool is closed")
        if self.pool is None:
            self.pool = pool.ThreadedConnectionPool(
                self.pool_min, self.pool_max, self.dsn
            )
        return self.pool

    @contextlib.contextmanager
    def connection(self):
        conn = self._get_pool().getconn()
        try:
            conn.autocommit = False
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._get_pool().putconn(conn)

    def _is_transient_error(self, exc: Exception) -> bool:
        transient_types = (
            OperationalError,
            InterfaceError,
            pg_errors.SerializationFailure,
            pg_errors.DeadlockDetected,
            pg_errors.TransactionRollbackError,
        )
        return isinstance(exc, transient_types)

    def _execute_with_retry(self, operation):
        attempt = 0
        while True:
            try:
                return operation()
            except Exception as exc:  # noqa: BLE001
                attempt += 1
                if not self._is_transient_error(exc) or attempt >= self.max_retries:
                    raise
                delay = self.retry_backoff_seconds * (2 ** (attempt - 1))
                time.sleep(delay)

    def _record_health(self, *, success: bool, error: Exception | None = None) -> None:
        now = time.monotonic()
        self._health_cache_timestamp = now
        self._health_cache_error = error if not success else None
        if success:
            self._consecutive_failures = 0
            self._circuit_open_until = None
            return

        self._consecutive_failures += 1
        if self._consecutive_failures >= self.circuit_breaker_threshold:
            self._circuit_open_until = now + self.circuit_breaker_reset_seconds

    def check(self) -> None:
        now = time.monotonic()
        if self._circuit_open_until and now < self._circuit_open_until:
            raise RuntimeError("database circuit breaker open")

        if (
            self._health_cache_timestamp is not None
            and now - self._health_cache_timestamp < self.healthcheck_cache_ttl_seconds
        ):
            if self._health_cache_error:
                raise self._health_cache_error
            return

        def _run_healthcheck() -> None:
            with self.connection() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1;")

        try:
            self._execute_with_retry(_run_healthcheck)
            self._record_health(success=True)
        except Exception as exc:
            self._record_health(success=False, error=exc)
            raise

    def run_migrations(self, *, config_path: Optional[str] = None) -> None:
        if self._migrated or not config_module.settings.run_migrations_on_startup:
            return

        config_path = config_path or config_module.settings.alembic_config
        try:
            from alembic import command
            from alembic.config import Config
        except ImportError as exc:
            raise RuntimeError("Alembic is required to run migrations") from exc

        alembic_cfg = Config(config_path)
        alembic_cfg.set_main_option("sqlalchemy.url", self.dsn)
        command.upgrade(alembic_cfg, "head")
        self._migrated = True

    def close(self) -> None:
        if self._closed:
            return
        pool_obj = getattr(self, "pool", None)
        close_pool = getattr(pool_obj, "closeall", None) if pool_obj else None
        if callable(close_pool):
            close_pool()
        self._closed = True
