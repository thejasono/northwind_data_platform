"""Enforce append-only semantics for business mutation audit events."""

from __future__ import annotations

from alembic import op

revision = "0008_business_mutation_immut"
down_revision = "0007_business_mutation_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_block_business_mutation_audit_changes()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'app.business_mutation_audit_events is append-only; % is not allowed', TG_OP
                USING ERRCODE = '55000';
        END;
        $$;
        """
    )
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_block_business_mutation_audit_update_delete
        ON app.business_mutation_audit_events;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_block_business_mutation_audit_update_delete
        BEFORE UPDATE OR DELETE
        ON app.business_mutation_audit_events
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_block_business_mutation_audit_changes();
        """
    )



def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_block_business_mutation_audit_update_delete
        ON app.business_mutation_audit_events;
        """
    )
    op.execute(
        "DROP FUNCTION IF EXISTS app.fn_block_business_mutation_audit_changes();"
    )
