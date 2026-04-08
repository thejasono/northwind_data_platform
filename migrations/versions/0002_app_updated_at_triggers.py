# Migration summary:
# - Defines app.set_updated_at() trigger function used to maintain updated_at columns.
# - Installs BEFORE UPDATE triggers on mutable app tables to enforce timestamp consistency.

from __future__ import annotations

from alembic import op

revision = "0002_app_updated_at_triggers"
down_revision = "0001_baseline_core_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.set_updated_at()
        RETURNS trigger
        AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.set_updated_at_and_bump_order_version()
        RETURNS trigger
        AS $$
        BEGIN
            NEW.updated_at = now();
            NEW.version = OLD.version + 1;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER set_updated_at_customers
        BEFORE UPDATE ON app.customers
        FOR EACH ROW
        EXECUTE FUNCTION app.set_updated_at();
        """
    )
    op.execute(
        """
        CREATE TRIGGER set_updated_at_products
        BEFORE UPDATE ON app.products
        FOR EACH ROW
        EXECUTE FUNCTION app.set_updated_at();
        """
    )
    op.execute(
        """
        CREATE TRIGGER set_updated_at_orders
        BEFORE UPDATE ON app.orders
        FOR EACH ROW
        EXECUTE FUNCTION app.set_updated_at_and_bump_order_version();
        """
    )
    op.execute(
        """
        CREATE TRIGGER set_updated_at_order_items
        BEFORE UPDATE ON app.order_items
        FOR EACH ROW
        EXECUTE FUNCTION app.set_updated_at();
        """
    )
    op.execute(
        """
        CREATE TRIGGER set_updated_at_inventory_movements
        BEFORE UPDATE ON app.inventory_movements
        FOR EACH ROW
        EXECUTE FUNCTION app.set_updated_at();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS set_updated_at_inventory_movements ON app.inventory_movements;"
    )
    op.execute("DROP TRIGGER IF EXISTS set_updated_at_order_items ON app.order_items;")
    op.execute("DROP TRIGGER IF EXISTS set_updated_at_orders ON app.orders;")
    op.execute("DROP TRIGGER IF EXISTS set_updated_at_products ON app.products;")
    op.execute("DROP TRIGGER IF EXISTS set_updated_at_customers ON app.customers;")
    op.execute("DROP FUNCTION IF EXISTS app.set_updated_at_and_bump_order_version();")
    op.execute("DROP FUNCTION IF EXISTS app.set_updated_at();")
