"""Seed app schema tables and initialize pipeline control state.

Operational notes and run procedures are documented in
`docs/domains/operations/testing_matrix.md`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import psycopg2
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg2 import sql
from schema.change_capture import DEFAULT_WATERMARK, WatermarkStore

from app.core.config import LOCAL_DEVELOPMENT_DB_NAME, LOCAL_DEVELOPMENT_DB_PASSWORD
from app.observability import configure_logging

configure_logging()

logger = logging.getLogger(__name__)

DEFAULT_DSN = os.getenv(
    "DATABASE_URL",
    "postgresql://"
    f"postgres:{LOCAL_DEVELOPMENT_DB_PASSWORD}"
    f"@db:5432/{LOCAL_DEVELOPMENT_DB_NAME}",
)

DEFAULT_SEED_MODE = os.getenv("SEED_MODE", "northwind")

SEED_METADATA_TABLE = "app.seed_metadata"

SEED_WATERMARK_RUN_ID = "seed"


@dataclass(frozen=True)
class SeedStatus:

    seeded_revision: str

    seed_mode: str

    seeded_at: dt.datetime


def _set_sequence(conn, table: str, column: str) -> None:
    """Realign sequences after explicit-ID seeds to prevent future PK collisions."""

    with conn.cursor() as cur:

        cur.execute(
            sql.SQL(
                """
                SELECT setval(
                    pg_get_serial_sequence(%s, %s),
                    COALESCE((SELECT MAX({column}) FROM {table}), 1)
                );
                """
            ).format(
                column=sql.Identifier(column), table=sql.Identifier(*table.split("."))
            ),
            (table, column),
        )


def _reset_app_tables(conn) -> None:
    """Apply full-reseed semantics: truncate all app seed targets before loading."""

    with conn.cursor() as cur:

        cur.execute(
            """
            TRUNCATE app.order_items, app.inventory_movements, app.orders, app.products, app.customers
            RESTART IDENTITY CASCADE;
            """
        )

    conn.commit()


def _seed_customers(conn) -> None:
    """Build deterministic legacy->app customer IDs used by downstream seed steps."""

    with conn.cursor() as cur:

        cur.execute("DROP TABLE IF EXISTS tmp_customer_map;")

        cur.execute(
            """
            CREATE TEMP TABLE tmp_customer_map AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY c.customer_id) AS app_customer_id,
                c.customer_id AS legacy_customer_id,
                lower(regexp_replace(COALESCE(NULLIF(c.contact_name, ''), c.company_name, 'customer_' || c.customer_id::text), '[^a-z0-9]+', '', 'gi')) || '@example.com' AS email
            FROM customers c
            ORDER BY c.customer_id;
            """
        )

        cur.execute(
            """
            INSERT INTO app.customers (customer_id, email, created_at, updated_at)
            SELECT app_customer_id, email, now(), now()
            FROM tmp_customer_map
            ORDER BY app_customer_id;
            """
        )

    conn.commit()

    _set_sequence(conn, "app.customers", "customer_id")

    logger.info("seeded app.customers")


def _seed_products(conn) -> None:

    with conn.cursor() as cur:

        cur.execute(
            """
            INSERT INTO app.products (product_id, sku, unit_price, is_active, created_at, updated_at)
            SELECT
                p.product_id,
                'SKU-' || p.product_id,
                p.unit_price,
                COALESCE(p.discontinued, 0) = 0,
                now(),
                now()
            FROM products p
            ORDER BY p.product_id;
            """
        )

    conn.commit()

    _set_sequence(conn, "app.products", "product_id")

    logger.info("seeded app.products")


def _seed_orders(conn) -> None:
    """Reuse tmp_customer_map to preserve customer references across copied orders."""

    with conn.cursor() as cur:

        cur.execute(
            """
            INSERT INTO app.orders (order_id, customer_id, status, order_ts, created_at, updated_at)
            SELECT
                o.order_id,
                cm.app_customer_id,
                CASE
                    WHEN o.shipped_date IS NOT NULL THEN 'SHIPPED'
                    WHEN o.required_date IS NOT NULL THEN 'PAID'
                    ELSE 'PENDING'
                END AS status,
                COALESCE(o.order_date, now())::timestamptz AS order_ts,
                COALESCE(o.order_date, now())::timestamptz AS created_at,
                COALESCE(o.shipped_date, o.required_date, o.order_date, now())::timestamptz AS updated_at
            FROM orders o
            JOIN tmp_customer_map cm ON cm.legacy_customer_id = o.customer_id
            ORDER BY o.order_id;
            """
        )

    conn.commit()

    _set_sequence(conn, "app.orders", "order_id")

    logger.info("seeded app.orders")


def _seed_order_items(conn) -> None:

    with conn.cursor() as cur:

        cur.execute(
            """
            INSERT INTO app.order_items (order_item_id, order_id, product_id, quantity, unit_price, updated_at)
            SELECT
                ROW_NUMBER() OVER (ORDER BY od.order_id, od.product_id),
                od.order_id,
                od.product_id,
                od.quantity,
                od.unit_price,
                COALESCE(o.shipped_date, o.required_date, o.order_date, now())::timestamptz AS updated_at
            FROM order_details od
            JOIN orders o ON o.order_id = od.order_id
            ORDER BY od.order_id, od.product_id;
            """
        )

    conn.commit()

    _set_sequence(conn, "app.order_items", "order_item_id")

    logger.info("seeded app.order_items")


def _seed_inventory_movements(conn) -> None:
    """Create deterministic seed inventory history (baseline receipts + order shipments)."""

    with conn.cursor() as cur:

        cur.execute(
            """
            INSERT INTO app.inventory_movements (movement_id, product_id, movement_ts, delta_qty, reason, updated_at)
            SELECT
                ROW_NUMBER() OVER (ORDER BY p.product_id),
                p.product_id,
                now() - INTERVAL '7 days',
                100,
                'SEED_RECEIPT',
                now() - INTERVAL '7 days'
            FROM products p
            ORDER BY p.product_id;
            """
        )

        cur.execute(
            """
            WITH start_idx AS (
                SELECT COALESCE(MAX(movement_id), 0) AS offset FROM app.inventory_movements
            ),
            shipments AS (
                SELECT
                    ROW_NUMBER() OVER (ORDER BY od.order_id, od.product_id) + s.offset AS movement_id,
                    od.product_id,
                    COALESCE(o.shipped_date, o.required_date, o.order_date, now())::timestamptz AS movement_ts,
                    -od.quantity AS delta_qty,
                    'ORDER_SHIPMENT' AS reason,
                    COALESCE(o.shipped_date, o.required_date, o.order_date, now())::timestamptz AS updated_at
                FROM order_details od
                JOIN orders o ON o.order_id = od.order_id
                CROSS JOIN start_idx s
                ORDER BY od.order_id, od.product_id
            )
            INSERT INTO app.inventory_movements (movement_id, product_id, movement_ts, delta_qty, reason, updated_at)
            SELECT movement_id, product_id, movement_ts, delta_qty, reason, updated_at
            FROM shipments;
            """
        )

    conn.commit()

    _set_sequence(conn, "app.inventory_movements", "movement_id")

    logger.info("seeded app.inventory_movements")


def _seed_sample_data(conn) -> None:
    """Seed a small fixture dataset for local validation without public.* dependencies."""

    logger.info("seeding sample data (not dependent on northwind base tables)")

    now = dt.datetime.utcnow()

    customers = ["sample_one@example.com", "sample_two@example.com"]

    products = [
        ("SKU-100", 25.50, True),
        ("SKU-200", 10.00, True),
        ("SKU-300", 5.75, False),
    ]

    with conn.cursor() as cur:

        cur.executemany(
            "INSERT INTO app.customers (email, created_at, updated_at) VALUES (%s, %s, %s);",
            [(email, now, now) for email in customers],
        )

        cur.executemany(
            "INSERT INTO app.products (sku, unit_price, is_active, created_at, updated_at) VALUES (%s, %s, %s, %s, %s);",
            [(sku, price, active, now, now) for sku, price, active in products],
        )

        cur.execute(
            """
            INSERT INTO app.orders (customer_id, status, order_ts, created_at, updated_at)
            VALUES
                (1, 'PAID', %s, %s, %s),
                (2, 'SHIPPED', %s, %s, %s)
            RETURNING order_id;
            """,
            (
                now - dt.timedelta(days=2),
                now - dt.timedelta(days=2),
                now - dt.timedelta(days=2),
                now - dt.timedelta(days=1),
                now - dt.timedelta(days=1),
                now - dt.timedelta(days=1),
            ),
        )

        order_ids = [row[0] for row in cur.fetchall()]

        items: Iterable[tuple[int, int, int, float]] = [
            (order_ids[0], 1, 2, 25.50),
            (order_ids[0], 2, 1, 10.00),
            (order_ids[1], 2, 3, 10.00),
        ]

        cur.executemany(
            "INSERT INTO app.order_items (order_id, product_id, quantity, unit_price, updated_at) VALUES (%s, %s, %s, %s, %s);",
            [(o, p, q, price, now) for o, p, q, price in items],
        )

        movements = [
            (1, now - dt.timedelta(days=3), 100, "SEED_RECEIPT"),
            (2, now - dt.timedelta(days=2), 50, "SEED_RECEIPT"),
            (1, now - dt.timedelta(days=1), -2, "ORDER_SHIPMENT"),
            (2, now - dt.timedelta(days=1), -4, "ORDER_SHIPMENT"),
        ]

        cur.executemany(
            "INSERT INTO app.inventory_movements (product_id, movement_ts, delta_qty, reason, updated_at) VALUES (%s, %s, %s, %s, %s);",
            [(p, ts, delta, reason, now) for p, ts, delta, reason in movements],
        )

    conn.commit()

    _set_sequence(conn, "app.customers", "customer_id")

    _set_sequence(conn, "app.products", "product_id")

    _set_sequence(conn, "app.orders", "order_id")

    _set_sequence(conn, "app.order_items", "order_item_id")

    _set_sequence(conn, "app.inventory_movements", "movement_id")

    logger.info("seeded sample app data")


def _seed_raw_mirror(conn) -> None:
    """Mirror seeded app tables into raw.* payload tables for dbt-based tests."""

    with conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS raw;")
        for table in ("customers", "products", "orders", "order_items", "inventory_movements"):
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS raw.{table} (
                        run_id TEXT NOT NULL,
                        run_date DATE NOT NULL,
                        source_pk_hash TEXT NOT NULL,
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL,
                        loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        PRIMARY KEY (run_id, source_pk_hash, run_date)
                    );
                    """
                ).format(table=sql.Identifier(table))
            )
            cur.execute(
                sql.SQL("DELETE FROM raw.{table} WHERE run_id = %s;").format(
                    table=sql.Identifier(table)
                ),
                (SEED_WATERMARK_RUN_ID,),
            )

        cur.execute(
            """
            INSERT INTO raw.customers (run_id, run_date, source_pk_hash, payload, updated_at)
            SELECT %s, CURRENT_DATE, customer_id::text, jsonb_build_object(
                'customer_id', customer_id,
                'email', email,
                'created_at', created_at,
                'updated_at', updated_at
            ), updated_at
            FROM app.customers;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )
        cur.execute(
            """
            INSERT INTO raw.products (run_id, run_date, source_pk_hash, payload, updated_at)
            SELECT %s, CURRENT_DATE, product_id::text, jsonb_build_object(
                'product_id', product_id,
                'sku', sku,
                'unit_price', unit_price,
                'is_active', is_active,
                'created_at', created_at,
                'updated_at', updated_at
            ), updated_at
            FROM app.products;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )
        cur.execute(
            """
            INSERT INTO raw.orders (run_id, run_date, source_pk_hash, payload, updated_at)
            SELECT %s, CURRENT_DATE, order_id::text, jsonb_build_object(
                'order_id', order_id,
                'customer_id', customer_id,
                'status', status,
                'order_ts', order_ts,
                'created_at', created_at,
                'updated_at', updated_at
            ), updated_at
            FROM app.orders;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )
        cur.execute(
            """
            INSERT INTO raw.order_items (run_id, run_date, source_pk_hash, payload, updated_at)
            SELECT %s, CURRENT_DATE, order_item_id::text, jsonb_build_object(
                'order_item_id', order_item_id,
                'order_id', order_id,
                'product_id', product_id,
                'quantity', quantity,
                'unit_price', unit_price,
                'updated_at', updated_at
            ), updated_at
            FROM app.order_items;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )
        cur.execute(
            """
            INSERT INTO raw.inventory_movements (run_id, run_date, source_pk_hash, payload, updated_at)
            SELECT %s, CURRENT_DATE, movement_id::text, jsonb_build_object(
                'movement_id', movement_id,
                'product_id', product_id,
                'movement_ts', movement_ts,
                'delta_qty', delta_qty,
                'reason', reason,
                'updated_at', updated_at
            ), updated_at
            FROM app.inventory_movements;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )

    conn.commit()

    logger.info("seeded raw mirror tables")


def _baseline_watermarks(conn, tables: Sequence[str]) -> None:
    """Set DEFAULT_WATERMARK for all seeded tables so first incremental run is exhaustive."""

    with conn.cursor() as cur:

        cur.execute("CREATE SCHEMA IF NOT EXISTS raw;")

        cur.execute(
            """
            INSERT INTO raw.pipeline_runs (
                run_id,
                run_date,
                status,
                started_at,
                finished_at,
                dbt_status,
                row_counts,
                run_source
            )
            VALUES (%s, CURRENT_DATE, 'SUCCESS', now(), now(), 'SKIPPED', '{}'::jsonb, 'seed')
            ON CONFLICT (run_id) DO NOTHING;
            """,
            (SEED_WATERMARK_RUN_ID,),
        )

    conn.commit()

    store = WatermarkStore(conn, schema="raw")

    store.ensure_table()

    for table in tables:

        store.update_watermark(table, DEFAULT_WATERMARK, run_id=SEED_WATERMARK_RUN_ID)

    logger.info("initialized pipeline_state watermarks", extra={"tables": tables})


def _table_exists(conn, qualified_name: str) -> bool:

    with conn.cursor() as cur:

        cur.execute("SELECT to_regclass(%s);", (qualified_name,))

        return cur.fetchone()[0] is not None


def _get_current_revision(conn) -> Optional[str]:
    """Read database Alembic revision; seeding is gated on this being present."""

    if not _table_exists(conn, "public.alembic_version"):

        return None

    with conn.cursor() as cur:

        cur.execute("SELECT version_num FROM alembic_version LIMIT 1;")

        row = cur.fetchone()

    return row[0] if row else None


def _get_expected_head(alembic_ini: str = "alembic.ini") -> Optional[str]:
    """Resolve project migration head for revision drift checks during seeding."""

    config = Config(alembic_ini)

    script = ScriptDirectory.from_config(config)

    return script.get_current_head()


def _get_existing_seed(conn) -> Optional[SeedStatus]:
    """Return latest seed metadata row used for revision+mode idempotency checks."""

    if not _table_exists(conn, SEED_METADATA_TABLE):

        return None

    with conn.cursor() as cur:

        cur.execute(
            """
            SELECT seeded_revision, seed_mode, seeded_at
            FROM app.seed_metadata
            ORDER BY seeded_at DESC
            LIMIT 1;
            """
        )

        row = cur.fetchone()

    if not row:

        return None

    return SeedStatus(row[0], row[1], row[2])


def _record_seed(conn, revision: str, mode: str) -> None:
    """Persist seed revision/mode so reruns can skip unless --force or inputs change."""

    with conn.cursor() as cur:

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS app.seed_metadata (
                seed_id SERIAL PRIMARY KEY,
                seeded_revision TEXT NOT NULL,
                seed_mode TEXT NOT NULL,
                seeded_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )

        cur.execute(
            """
            INSERT INTO app.seed_metadata (seeded_revision, seed_mode)
            VALUES (%s, %s);
            """,
            (revision, mode),
        )

    conn.commit()

    logger.info("recorded seed metadata", extra={"revision": revision, "mode": mode})


def main() -> int:
    """Run guarded seeding workflow with revision checks and metadata-based idempotency."""

    parser = argparse.ArgumentParser(
        description="Seed app schema from Northwind sample data and initialize watermarks."
    )

    parser.add_argument(
        "--dsn",
        default=DEFAULT_DSN,
        help=f"Postgres DSN (default: {DEFAULT_DSN})",
    )

    parser.add_argument(
        "--mode",
        choices=("northwind", "sample"),
        default=DEFAULT_SEED_MODE,
        help="Seed source. 'northwind' consumes public Northwind tables, 'sample' generates synthetic fixtures.",
    )

    parser.add_argument(
        "--force",
        action="store_true",
        help="Force reseed even if the current alembic revision/mode have already been applied.",
    )

    args = parser.parse_args()

    conn = psycopg2.connect(args.dsn)

    try:

        current_revision = _get_current_revision(conn)

        expected_head = _get_expected_head()

        if current_revision is None:

            logger.error(
                "No alembic_version present in the database; run migrations before seeding."
            )

            return 1

        if expected_head and current_revision != expected_head:

            logger.warning(
                "Database revision does not match project head",
                extra={
                    "database_revision": current_revision,
                    "project_head": expected_head,
                },
            )

        existing_seed = _get_existing_seed(conn)

        if existing_seed and not args.force:

            if (
                existing_seed.seeded_revision == current_revision
                and existing_seed.seed_mode == args.mode
            ):

                logger.info(
                    "Seed already applied for current revision and mode; skipping",
                    extra={
                        "revision": existing_seed.seeded_revision,
                        "mode": existing_seed.seed_mode,
                        "seeded_at": existing_seed.seeded_at.isoformat(),
                    },
                )

                return 0

            logger.info(
                "Existing seed metadata differs from current request; reseeding",
                extra={
                    "existing_revision": existing_seed.seeded_revision,
                    "existing_mode": existing_seed.seed_mode,
                    "requested_mode": args.mode,
                },
            )

        _reset_app_tables(conn)

        if args.mode == "sample":

            _seed_sample_data(conn)

        else:

            _seed_customers(conn)

            _seed_products(conn)

            _seed_orders(conn)

            _seed_order_items(conn)

            _seed_inventory_movements(conn)

        _seed_raw_mirror(conn)

        _baseline_watermarks(
            conn,
            (
                "app.customers",
                "app.products",
                "app.orders",
                "app.order_items",
                "app.inventory_movements",
            ),
        )

        _record_seed(conn, current_revision, args.mode)

    finally:

        conn.close()

    logger.info("seed completed")

    return 0


if __name__ == "__main__":

    raise SystemExit(main())
