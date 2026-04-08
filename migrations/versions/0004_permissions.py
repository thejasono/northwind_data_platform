# Migration summary:
# - Applies app schema ownership and RW grants only when expected roles already exist.
# - Configures matching default privileges so future tables/sequences inherit access policy.

from __future__ import annotations

from alembic import op

revision = "0004_permissions"
down_revision = "0003_pipeline_state_last_run_fk"
branch_labels = None
depends_on = None

APP_SCHEMA = "app"
APP_OWNER_ROLE = "app_owner"
APP_RW_ROLE = "app_rw"


def upgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_OWNER_ROLE}') THEN
                ALTER SCHEMA {APP_SCHEMA} OWNER TO {APP_OWNER_ROLE};
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_RW_ROLE}') THEN
                GRANT USAGE ON SCHEMA {APP_SCHEMA} TO {APP_RW_ROLE};
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {APP_SCHEMA} TO {APP_RW_ROLE};
                GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {APP_SCHEMA} TO {APP_RW_ROLE};
                ALTER DEFAULT PRIVILEGES IN SCHEMA {APP_SCHEMA}
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_RW_ROLE};
                ALTER DEFAULT PRIVILEGES IN SCHEMA {APP_SCHEMA}
                    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {APP_RW_ROLE};
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_RW_ROLE}') THEN
                ALTER DEFAULT PRIVILEGES IN SCHEMA {APP_SCHEMA}
                    REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_RW_ROLE};
                ALTER DEFAULT PRIVILEGES IN SCHEMA {APP_SCHEMA}
                    REVOKE USAGE, SELECT, UPDATE ON SEQUENCES FROM {APP_RW_ROLE};
                REVOKE USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {APP_SCHEMA} FROM {APP_RW_ROLE};
                REVOKE SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {APP_SCHEMA} FROM {APP_RW_ROLE};
                REVOKE USAGE ON SCHEMA {APP_SCHEMA} FROM {APP_RW_ROLE};
            END IF;
        END $$;
        """
    )
