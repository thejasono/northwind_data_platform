# Migration summary:
# - Adds raw.pipeline_state.last_run_id foreign key to raw.pipeline_runs(run_id).
# - Uses ON DELETE SET NULL to preserve state rows when run records are removed.
# - Nulls orphaned references first, then validates constraint to lock policy in.

from __future__ import annotations

from alembic import op

revision = "0003_pipeline_state_last_run_fk"
down_revision = "0002_app_updated_at_triggers"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "fk_pipeline_state_last_run_id"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE raw.pipeline_state
        ADD CONSTRAINT {CONSTRAINT_NAME}
        FOREIGN KEY (last_run_id)
        REFERENCES raw.pipeline_runs(run_id)
        ON DELETE SET NULL
        NOT VALID;
        """
    )
    op.execute(
        """
        UPDATE raw.pipeline_state ps
        SET last_run_id = NULL
        WHERE last_run_id IS NOT NULL
          AND NOT EXISTS (
            SELECT 1
            FROM raw.pipeline_runs pr
            WHERE pr.run_id = ps.last_run_id
          );
        """
    )
    op.execute(
        f"""
        ALTER TABLE raw.pipeline_state
        VALIDATE CONSTRAINT {CONSTRAINT_NAME};
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE raw.pipeline_state
        DROP CONSTRAINT IF EXISTS {CONSTRAINT_NAME};
        """
    )
