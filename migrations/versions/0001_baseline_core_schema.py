# Migration summary:
# - Creates app/raw schemas and baseline OLTP + pipeline metadata tables.
# - Adds core supporting indexes used by common app query/filter patterns.
# - Intentionally excludes trigger and FK-policy concerns for later focused revisions.

from __future__ import annotations

from alembic import op

revision = "0001_baseline_core_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS app;")
    op.execute("CREATE SCHEMA IF NOT EXISTS raw;")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.customers (
            customer_id BIGSERIAL PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.products (
            product_id BIGSERIAL PRIMARY KEY,
            sku TEXT NOT NULL UNIQUE,
            unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.orders (
            order_id BIGSERIAL PRIMARY KEY,
            customer_id BIGINT NOT NULL REFERENCES app.customers(customer_id),
            status TEXT NOT NULL DEFAULT 'PENDING',
            order_ts TIMESTAMPTZ NOT NULL DEFAULT now(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            version INTEGER NOT NULL DEFAULT 1,
            CONSTRAINT order_status_valid CHECK (status IN ('PENDING', 'PAID', 'SHIPPED', 'CANCELLED'))
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.order_items (
            order_item_id BIGSERIAL PRIMARY KEY,
            order_id BIGINT NOT NULL REFERENCES app.orders(order_id) ON DELETE CASCADE,
            product_id BIGINT NOT NULL REFERENCES app.products(product_id),
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.inventory_movements (
            movement_id BIGSERIAL PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES app.products(product_id),
            movement_ts TIMESTAMPTZ NOT NULL,
            delta_qty INTEGER NOT NULL,
            reason TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT inventory_movement_nonzero_delta CHECK (delta_qty <> 0)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS raw.pipeline_runs (
            run_id TEXT PRIMARY KEY,
            run_date DATE NOT NULL,
            status TEXT NOT NULL,
            run_source TEXT,
            run_ts TIMESTAMPTZ NOT NULL DEFAULT now(),
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ,
            rows_loaded JSONB,
            row_counts JSONB,
            dbt_status TEXT,
            error TEXT,
            run_duration_ms BIGINT,
            trace_id TEXT,
            span_id TEXT
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS raw.pipeline_state (
            source_table TEXT PRIMARY KEY,
            watermark TIMESTAMPTZ NOT NULL,
            last_pk TEXT,
            last_run_id TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_orders_customer_id ON app.orders (customer_id);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_orders_order_ts ON app.orders (order_ts);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_orders_status ON app.orders (status);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_orders_status_order_ts ON app.orders (status, order_ts DESC);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_order_items_order_id ON app.order_items (order_id);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_order_items_product_id ON app.order_items (product_id);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_inventory_movements_product_id ON app.inventory_movements (product_id);"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_pipeline_runs_run_date ON raw.pipeline_runs (run_date);"
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS raw CASCADE;")
    op.execute("DROP SCHEMA IF EXISTS app CASCADE;")
