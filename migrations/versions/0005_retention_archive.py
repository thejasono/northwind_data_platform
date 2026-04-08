"""Consolidated retention archive migration with partition cutover."""

from __future__ import annotations

from alembic import op

revision = "0005_retention_archive"
down_revision = "0004_permissions"
branch_labels = None
depends_on = None

TABLES = (
    "customers",
    "products",
    "orders",
    "order_items",
    "inventory_movements",
)


def _create_partition_table(table_name: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            PERFORM set_config('lock_timeout', '5s', true);
            PERFORM set_config('statement_timeout', '60s', true);

            IF to_regclass('raw.{table_name}') IS NULL THEN
                RETURN;
            END IF;

            IF to_regclass('raw.{table_name}_partitioned') IS NULL THEN
                EXECUTE '
                    CREATE TABLE raw.{table_name}_partitioned (
                        run_id TEXT NOT NULL,
                        run_date DATE NOT NULL,
                        source_pk_hash TEXT NOT NULL,
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL,
                        loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        PRIMARY KEY (run_id, source_pk_hash, run_date)
                    ) PARTITION BY RANGE (run_date)
                ';
            END IF;

            EXECUTE '
                CREATE TABLE IF NOT EXISTS raw.{table_name}_partitioned_default
                PARTITION OF raw.{table_name}_partitioned DEFAULT
            ';
        END;
        $$;
        """
    )


def _copy_to_partition_table(table_name: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            PERFORM set_config('lock_timeout', '5s', true);
            PERFORM set_config('statement_timeout', '60s', true);

            IF to_regclass('raw.{table_name}') IS NULL
               OR to_regclass('raw.{table_name}_partitioned') IS NULL THEN
                RETURN;
            END IF;

            EXECUTE '
                INSERT INTO raw.{table_name}_partitioned (
                    run_id,
                    run_date,
                    source_pk_hash,
                    payload,
                    updated_at,
                    loaded_at
                )
                SELECT run_id, run_date, source_pk_hash, payload, updated_at, loaded_at
                FROM raw.{table_name}
                ON CONFLICT (run_id, source_pk_hash, run_date) DO NOTHING
            ';
        END;
        $$;
        """
    )


def _assert_parity(table_name: str, source_table: str, target_table: str) -> None:
    op.execute(
        f"""
        DO $$
        DECLARE
            v_source_count BIGINT;
            v_target_count BIGINT;
            v_source_checksum TEXT;
            v_target_checksum TEXT;
        BEGIN
            PERFORM set_config('lock_timeout', '5s', true);
            PERFORM set_config('statement_timeout', '60s', true);

            IF to_regclass('raw.{source_table}') IS NULL OR to_regclass('raw.{target_table}') IS NULL THEN
                RETURN;
            END IF;

            EXECUTE 'SELECT COUNT(*) FROM raw.' || quote_ident('{source_table}') INTO v_source_count;
            EXECUTE 'SELECT COUNT(*) FROM raw.' || quote_ident('{target_table}') INTO v_target_count;

            IF v_source_count <> v_target_count THEN
                RAISE EXCEPTION 'Parity check failed for %.%: count mismatch % <> %',
                    'raw', '{table_name}', v_source_count, v_target_count;
            END IF;

            EXECUTE '
                SELECT md5(COALESCE(string_agg(
                    md5(
                        COALESCE(run_id, '''') || ''|'' ||
                        COALESCE(run_date::text, '''') || ''|'' ||
                        COALESCE(source_pk_hash, '''') || ''|'' ||
                        COALESCE(payload::text, '''') || ''|'' ||
                        COALESCE(updated_at::text, '''') || ''|'' ||
                        COALESCE(loaded_at::text, '''')
                    ),
                    ''''
                    ORDER BY run_date, run_id, source_pk_hash
                ), ''''))
                FROM raw.' || quote_ident('{source_table}')
            INTO v_source_checksum;

            EXECUTE '
                SELECT md5(COALESCE(string_agg(
                    md5(
                        COALESCE(run_id, '''') || ''|'' ||
                        COALESCE(run_date::text, '''') || ''|'' ||
                        COALESCE(source_pk_hash, '''') || ''|'' ||
                        COALESCE(payload::text, '''') || ''|'' ||
                        COALESCE(updated_at::text, '''') || ''|'' ||
                        COALESCE(loaded_at::text, '''')
                    ),
                    ''''
                    ORDER BY run_date, run_id, source_pk_hash
                ), ''''))
                FROM raw.' || quote_ident('{target_table}')
            INTO v_target_checksum;

            IF v_source_checksum IS DISTINCT FROM v_target_checksum THEN
                RAISE EXCEPTION 'Parity check failed for %.%: checksum mismatch % <> %',
                    'raw', '{table_name}', v_source_checksum, v_target_checksum;
            END IF;
        END;
        $$;
        """
    )


def _swap_partition_table(table_name: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            PERFORM set_config('lock_timeout', '5s', true);
            PERFORM set_config('statement_timeout', '60s', true);

            IF to_regclass('raw.{table_name}') IS NULL
               OR to_regclass('raw.{table_name}_partitioned') IS NULL THEN
                RETURN;
            END IF;

            IF EXISTS (
                SELECT 1
                FROM pg_partitioned_table p
                JOIN pg_class c ON c.oid = p.partrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'raw' AND c.relname = '{table_name}'
            ) THEN
                IF to_regclass('raw.{table_name}_default') IS NULL THEN
                    EXECUTE '
                        CREATE TABLE IF NOT EXISTS raw.{table_name}_default
                        PARTITION OF raw.{table_name} DEFAULT
                    ';
                END IF;
                IF to_regclass('raw.{table_name}_partitioned') IS NOT NULL THEN
                    EXECUTE 'DROP TABLE IF EXISTS raw.{table_name}_partitioned_default';
                    EXECUTE 'DROP TABLE IF EXISTS raw.{table_name}_partitioned';
                END IF;
                RETURN;
            END IF;

            EXECUTE 'ALTER TABLE raw.{table_name} RENAME TO {table_name}_legacy_tmp';
            EXECUTE 'ALTER TABLE raw.{table_name}_partitioned RENAME TO {table_name}';

            IF to_regclass('raw.{table_name}_partitioned_default') IS NOT NULL THEN
                EXECUTE 'ALTER TABLE raw.{table_name}_partitioned_default RENAME TO {table_name}_default';
            END IF;

            EXECUTE 'DROP TABLE IF EXISTS raw.{table_name}_legacy_tmp';
        END;
        $$;
        """
    )


def _rebuild_non_partitioned_table(table_name: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            PERFORM set_config('lock_timeout', '5s', true);
            PERFORM set_config('statement_timeout', '60s', true);

            IF to_regclass('raw.{table_name}') IS NULL THEN
                RETURN;
            END IF;

            IF NOT EXISTS (
                SELECT 1
                FROM pg_partitioned_table p
                JOIN pg_class c ON c.oid = p.partrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'raw' AND c.relname = '{table_name}'
            ) THEN
                RETURN;
            END IF;

            EXECUTE '
                CREATE TABLE raw.{table_name}_legacy_tmp (
                    run_id TEXT NOT NULL,
                    run_date DATE NOT NULL,
                    source_pk_hash TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL,
                    loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (run_id, source_pk_hash, run_date)
                )
            ';

            EXECUTE '
                INSERT INTO raw.{table_name}_legacy_tmp (
                    run_id,
                    run_date,
                    source_pk_hash,
                    payload,
                    updated_at,
                    loaded_at
                )
                SELECT run_id, run_date, source_pk_hash, payload, updated_at, loaded_at
                FROM raw.{table_name}
            ';

            EXECUTE 'DROP TABLE raw.{table_name} CASCADE';
            EXECUTE 'ALTER TABLE raw.{table_name}_legacy_tmp RENAME TO {table_name}';
        END;
        $$;
        """
    )


def upgrade() -> None:
    op.execute("SET lock_timeout TO '5s';")
    op.execute("SET statement_timeout TO '60s';")

    op.execute("CREATE SCHEMA IF NOT EXISTS archive;")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS archive.retention_job_runs (
            job_run_id BIGSERIAL PRIMARY KEY,
            job_name TEXT NOT NULL,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ,
            status TEXT NOT NULL,
            details JSONB
        );
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS raw.pipeline_state_history (
            snapshot_date DATE NOT NULL,
            source_table TEXT NOT NULL,
            last_watermark TIMESTAMPTZ NOT NULL,
            run_id TEXT,
            last_pk JSONB NOT NULL DEFAULT '[]'::jsonb,
            captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (snapshot_date, source_table)
        ) PARTITION BY RANGE (snapshot_date);
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS raw.pipeline_state_history_default
        PARTITION OF raw.pipeline_state_history DEFAULT;
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS archive.pipeline_runs_archive (
            run_id TEXT PRIMARY KEY,
            run_date DATE NOT NULL,
            status TEXT NOT NULL,
            run_ts TIMESTAMPTZ NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ,
            rows_loaded JSONB,
            row_counts JSONB,
            dbt_status TEXT,
            error TEXT,
            run_duration_ms BIGINT,
            trace_id TEXT,
            span_id TEXT,
            run_source TEXT,
            archived_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    for table_name in TABLES:
        _create_partition_table(table_name)
        _copy_to_partition_table(table_name)
        _assert_parity(table_name, table_name, f"{table_name}_partitioned")
        _swap_partition_table(table_name)


def downgrade() -> None:
    op.execute("SET lock_timeout TO '5s';")
    op.execute("SET statement_timeout TO '60s';")

    for table_name in TABLES:
        _rebuild_non_partitioned_table(table_name)

    op.execute("DROP TABLE IF EXISTS raw.pipeline_state_history CASCADE;")
    op.execute("DROP TABLE IF EXISTS archive.pipeline_runs_archive;")
    op.execute("DROP TABLE IF EXISTS archive.retention_job_runs;")
    op.execute("DROP SCHEMA IF EXISTS archive;")
