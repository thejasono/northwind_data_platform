import hashlib
import json
import os
import subprocess
import sys
from importlib import reload
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2 import OperationalError
from psycopg2 import pool as psycopg_pool

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")
os.environ.setdefault("API_KEYS", json.dumps({"test-suite-key": "admin"}))
os.environ.setdefault(
    "API_ROLE_SCOPES",
    json.dumps(
        {"admin": ["read", "write"], "read-only": ["read"], "read": ["read"]}
    ),
)
os.environ.setdefault("API_KEY_HASHES", "")
os.environ.setdefault("API_KEY_SECRET_PATH", "")
os.environ.setdefault("API_KEY_TABLE", "")
os.environ.setdefault("ENV", "local")

os.environ.setdefault("PROJECT_DATABASE_NAME", "template_test_db")
os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/"
    f"{os.environ['PROJECT_DATABASE_NAME']}",
)

TEST_DSN = os.getenv("TEST_DATABASE_URL", os.environ["TEST_DATABASE_URL"])
TEST_DBT_PROJECT_DIR = ROOT


def _assert_dbt_project_dir(project_dir: Path) -> Path:
    project_file = project_dir / "dbt_project.yml"
    if not project_file.is_file():
        raise AssertionError(
            "Configured dbt project_dir must contain dbt_project.yml. "
            f"Received project_dir={project_dir} expected_file={project_file}"
        )
    return project_dir


def _db_env_from_dsn(dsn: str) -> dict:
    parsed = urlparse(dsn)
    return {
        "DATABASE_URL": dsn,
        "DB_HOST": parsed.hostname or "localhost",
        "DB_PORT": str(parsed.port or 5432),
        "DB_USER": parsed.username or "postgres",
        "DB_PASSWORD": parsed.password or "local-dev-postgres-password",
        "DB_NAME": (parsed.path or "/postgres").lstrip("/"),
    }


def _connect_or_skip() -> None:
    try:
        conn = psycopg2.connect(TEST_DSN)
        conn.close()
    except OperationalError:
        pytest.skip(
            "requires local Postgres service (set TEST_DATABASE_URL or DATABASE_URL)"
        )


def _base_test_env(dsn: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(_db_env_from_dsn(dsn))
    env.setdefault("DBT_PROFILES_DIR", ".")
    env["DATABASE_URL"] = dsn
    env["RUN_MIGRATIONS_ON_STARTUP"] = "false"
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        f"{ROOT}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(ROOT)
    )
    return env


def _ensure_test_customer_exists(dsn: str) -> None:
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.customers (customer_id, email)
            VALUES (%s, %s)
            ON CONFLICT (customer_id) DO NOTHING;
            """,
            (98765, "integration-orders-98765@example.com"),
        )


def _seed_sample_data(dsn: str) -> None:
    env = _base_test_env(dsn)
    seed_cmd = [
        sys.executable,
        "-m",
        "scripts.pipeline.seed_app",
        "--dsn",
        dsn,
        "--mode",
        "sample",
    ]
    seed_result = subprocess.run(
        seed_cmd,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if seed_result.returncode != 0:
        raise AssertionError(
            "seed_app sample load failed. "
            f"command={seed_cmd!r} dsn={dsn!r} returncode={seed_result.returncode}\n"
            f"stdout:\n{seed_result.stdout}\n"
            f"stderr:\n{seed_result.stderr}"
        )


def _prepare_warehouse_state(dsn: str) -> None:
    env = _base_test_env(dsn)
    project_dir = str(_assert_dbt_project_dir(TEST_DBT_PROJECT_DIR))
    if (TEST_DBT_PROJECT_DIR / "packages.yml").exists():
        subprocess.run(
            ["dbt", "deps", "--project-dir", project_dir, "--profiles-dir", "."],
            check=True,
            env=env,
        )
    subprocess.run(
        ["dbt", "run", "--project-dir", project_dir, "--profiles-dir", "."],
        check=True,
        env=env,
    )
    subprocess.run(
        ["dbt", "test", "--project-dir", project_dir, "--profiles-dir", "."],
        check=True,
        env=env,
    )
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS analytics;")
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.views
            WHERE table_schema = 'analytics_analytics';
            """
        )
        for (view_name,) in cur.fetchall():
            cur.execute(
                f'CREATE OR REPLACE VIEW analytics."{view_name}" AS SELECT * FROM analytics_analytics."{view_name}";'
            )


@pytest.fixture
def app_factory(monkeypatch):
    def _factory(
        api_key: str = "test-key",
        *,
        api_key_role: str = "admin",
        hashed: bool = False,
        max_requests: int = 100,
        window_seconds: int = 60,
        identifier_ttl_seconds: int = 300,
        max_identifiers: int = 10000,
        db_override=None,
    ):
        monkeypatch.setenv("API_KEY_SECRET_PATH", "")
        monkeypatch.setenv("API_KEY_TABLE", "")
        monkeypatch.setenv(
            "API_ROLE_SCOPES",
            json.dumps(
                {"admin": ["read", "write"], "read-only": ["read"], "read": ["read"]}
            ),
        )
        monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", str(max_requests))
        monkeypatch.setenv("RATE_LIMIT_ROUTE_TIERS", "")
        monkeypatch.setenv("RATE_LIMIT_ROLE_TIERS", "")
        monkeypatch.setenv("RATE_LIMIT_TIER_LIMITS", "")
        monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", str(window_seconds))
        monkeypatch.setenv(
            "RATE_LIMIT_IDENTIFIER_TTL_SECONDS", str(identifier_ttl_seconds)
        )
        monkeypatch.setenv("RATE_LIMIT_MAX_IDENTIFIERS", str(max_identifiers))
        monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
        monkeypatch.setenv("REQUEST_SIZE_LIMIT_ENABLED", "true")
        monkeypatch.setenv(
            "DATABASE_URL", "postgresql://test:test@localhost:5432/not-used"
        )

        if hashed:
            digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
            monkeypatch.setenv("API_KEYS", "")
            monkeypatch.setenv("API_KEY_HASHES", json.dumps({digest: api_key_role}))
        else:
            monkeypatch.setenv("API_KEYS", json.dumps({api_key: api_key_role}))
            monkeypatch.setenv("API_KEY_HASHES", "")

        class DummyConnection:
            autocommit = False

            def commit(self):
                return None

            def rollback(self):
                return None

            def cursor(self, *_, **__):
                raise RuntimeError("database access disabled for app_factory tests")

        class DummyPool:
            def __init__(self, *_args, **_kwargs):
                self.closed = False
                self.conn = DummyConnection()

            def getconn(self):
                return self.conn

            def putconn(self, _conn):
                return None

            def closeall(self):
                self.closed = True

        monkeypatch.setattr(psycopg_pool, "ThreadedConnectionPool", DummyPool)

        from app.core import dependencies as api_dependencies
        import app.db as app_db
        from app.core import config as app_config
        from app.lifecycle import runtime as lifecycle_runtime
        from app.middleware import limits as middleware_limits
        from app.middleware import transport as transport_module
        from app.runtime import main as app_main

        reload(app_config)
        reload(app_db)
        reload(lifecycle_runtime)
        reload(api_dependencies)
        reload(middleware_limits)
        reload(transport_module)
        reload(app_main)
        app_main.reset_rate_limits()
        transport_module.settings = transport_module.config_module.settings

        if db_override is not None:
            db_instance = db_override
        else:
            from types import SimpleNamespace

            class DummyDb:
                def __init__(self):
                    self._idem = {}
                    self.mutation_audit_events = []

                def _get_pool(self):
                    return self

                def check(self):
                    return None

                def run_migrations(self, *args, **kwargs):
                    return None

                def close(self):
                    self.closed = True

                def add_inventory_movement(self, **kwargs):
                    return SimpleNamespace(movement_id=1, **kwargs)

                def list_inventory_levels(self, **kwargs):
                    return [(10, 5)], 1

                def get_inventory_levels(self):
                    return {10: 5}

                def get_idempotency_record(
                    self, *, principal_id, route, idempotency_key
                ):
                    return self._idem.get((principal_id, route, idempotency_key))

                def save_idempotency_record(
                    self,
                    *,
                    principal_id,
                    route,
                    idempotency_key,
                    request_hash,
                    status_code,
                    response_payload,
                    ttl_hours,
                ):
                    from types import SimpleNamespace

                    self._idem[(principal_id, route, idempotency_key)] = (
                        SimpleNamespace(
                            request_hash=request_hash,
                            status_code=status_code,
                            response_payload=response_payload,
                        )
                    )

                def append_business_mutation_audit_event(self, **kwargs):
                    self.mutation_audit_events.append(kwargs)

                def create_order(self, **kwargs):
                    item = SimpleNamespace(
                        order_item_id=1,
                        product_id=kwargs["items"][0]["product_id"],
                        quantity=kwargs["items"][0]["quantity"],
                        unit_price=kwargs["items"][0]["unit_price"],
                        extended_price=kwargs["items"][0]["unit_price"],
                    )
                    return SimpleNamespace(
                        order_id=1,
                        customer_id=kwargs["customer_id"],
                        status=kwargs["order_status"],
                        order_ts=kwargs["order_ts"],
                        created_at=kwargs["order_ts"],
                        updated_at=kwargs["order_ts"],
                        items=[item],
                    )

            db_instance = DummyDb()

        app_main.db = db_instance
        lifecycle_runtime.db = db_instance
        api_dependencies.db = db_instance
        app_main.app.dependency_overrides[app_main.get_db] = lambda: db_instance

        return app_main.app, db_instance

    return _factory


@pytest.fixture(scope="session")
def migrated_db():
    _connect_or_skip()

    env = _base_test_env(TEST_DSN)
    env["RUN_MIGRATIONS_ON_STARTUP"] = "true"

    import app.db as app_db
    from app.core import config as app_config

    os.environ.update(env)
    reload(app_config)
    reload(app_db)
    db_instance = app_db.PostgresDatabase(
        TEST_DSN, raw_schema="raw", analytics_schema="analytics"
    )
    db_instance.run_migrations()
    os.environ["RUN_MIGRATIONS_ON_STARTUP"] = "false"
    return TEST_DSN


@pytest.fixture(scope="session")
def seeded_app_db(migrated_db):
    _seed_sample_data(migrated_db)
    _ensure_test_customer_exists(migrated_db)
    return migrated_db


@pytest.fixture(scope="session")
def warehouse_prepared_db(seeded_app_db):
    _prepare_warehouse_state(seeded_app_db)
    return seeded_app_db


@pytest.fixture(scope="session")
def seeded_db(warehouse_prepared_db):
    return warehouse_prepared_db


def _build_test_client(dsn: str):
    os.environ["DATABASE_URL"] = dsn
    os.environ["RUN_MIGRATIONS_ON_STARTUP"] = "false"
    os.environ["API_KEYS"] = json.dumps({"test-suite-key": "admin"})
    os.environ["API_ROLE_SCOPES"] = json.dumps(
        {"admin": ["read", "write"], "read-only": ["read"], "read": ["read"]}
    )
    os.environ["API_KEY_HASHES"] = ""
    os.environ["API_KEY_SECRET_PATH"] = ""
    os.environ["API_KEY_TABLE"] = ""

    from app.core import dependencies as api_dependencies
    import app.db as app_db
    from app.core import config as app_config
    from app.middleware import limits as middleware_limits
    from app.runtime import main as app_main

    reload(app_config)
    reload(app_db)
    reload(api_dependencies)
    reload(middleware_limits)
    reload(app_main)
    app_main.reset_rate_limits()

    return TestClient(app_main.app, headers={"X-API-Key": "test-suite-key"})


@pytest.fixture
def client(app_factory):
    app, _ = app_factory(api_key="test-suite-key", api_key_role="admin")
    with TestClient(app, headers={"X-API-Key": "test-suite-key"}) as c:
        yield c


@pytest.fixture
def seeded_client(seeded_app_db):
    with _build_test_client(seeded_app_db) as c:
        yield c


@pytest.fixture
def warehouse_client(warehouse_prepared_db):
    with _build_test_client(warehouse_prepared_db) as c:
        yield c


@pytest.fixture
def db_connection(migrated_db):
    conn = psycopg2.connect(migrated_db)
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def auth_headers():
    return {"X-API-Key": "test-suite-key"}
