from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import psycopg2
from psycopg2 import sql

from app.core.config import local_development_database_dsn, settings
from app.observability import (
    configure_logging,
    configure_tracing_with_settings,
    instrument_psycopg2_tracing,
)
from schema.nightly_pipeline import (
    NightlyPipeline,
    SourceTableConfig,
)

configure_logging()
logger = logging.getLogger(__name__)

class SchedulerConfigError(RuntimeError):
    """Raised when scheduler/dbt invocation settings are invalid."""

# Default DSN for local runs; DATABASE_URL overrides when running in other environments.


DEFAULT_DSN = os.getenv(
    "DATABASE_URL",
    local_development_database_dsn(os.getenv("PROJECT_DATABASE_NAME", settings.project_database_name)),
)
DBT_COMMAND_TIMEOUT_SECONDS = int(os.getenv("DBT_COMMAND_TIMEOUT_SECONDS", "3600"))
POSTGRES_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("POSTGRES_CONNECT_TIMEOUT_SECONDS", "15")
)
DBT_RUN_SELECTION_MODE_ENV = "DBT_RUN_SELECTION_MODE"
DBT_RANGE_START_DATE_ENV = "DBT_RANGE_START_DATE"
DBT_RANGE_END_DATE_ENV = "DBT_RANGE_END_DATE"


def _get_pipeline_tracer():
    try:
        from opentelemetry import trace

        return trace.get_tracer("northwind.pipeline.run_nightly")
    except Exception:  # noqa: BLE001
        return None


@contextmanager
def _pipeline_span(
    tracer: Any | None, name: str, attributes: dict[str, Any] | None = None
) -> Iterator[Any | None]:
    if tracer is None:
        yield None
        return

    with tracer.start_as_current_span(name) as span:
        for key, value in (attributes or {}).items():
            if value is None:
                continue
            span.set_attribute(key, value)
        yield span


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


class LocalDbtRunner:
    def __init__(
        self,
        *,
        project_dir: str = ".",
        profiles_dir: str = ".",
        target: str | None = None,
        raw_schema: str = "raw",
        dbt_run_selection_mode: str | None = None,
        dbt_range_start_date: str | date | None = None,
        dbt_range_end_date: str | date | None = None,
    ) -> None:
        """Store stable dbt CLI settings shared by run/test invocations."""
        self.project_dir = project_dir
        self.profiles_dir = profiles_dir
        self.target = target
        self.raw_schema = raw_schema
        (
            self.dbt_run_selection_mode,
            self.dbt_range_start_date,
            self.dbt_range_end_date,
        ) = self._resolve_selection_configuration(
            mode=dbt_run_selection_mode,
            range_start_date=dbt_range_start_date,
            range_end_date=dbt_range_end_date,
        )

    def _invoke(
        self, args: Iterable[str], *, vars_payload: dict[str, str] | None = None
    ) -> None:
        """Build and execute a dbt CLI command with shared project/profile settings."""
        dbt_executable = "dbt"
        dbt_env: dict[str, str] | None = None
        if shutil.which("dbt") is None:
            fallback_dbt = Path("/opt/venv/bin/dbt")
            if fallback_dbt.exists():
                dbt_env = os.environ.copy()
                dbt_env["PATH"] = f"/opt/venv/bin:{dbt_env.get('PATH', '')}".rstrip(":")
            else:
                dbt_executable = None

        if dbt_executable is None:
            raise RuntimeError(
                "dbt CLI is not available in PATH. Re-run with --skip-dbt for ingestion-only mode, or run from the dedicated dbt compose service."
            )

        cmd = [
            dbt_executable,
            *args,
            "--project-dir",
            self.project_dir,
            "--profiles-dir",
            self.profiles_dir,
        ]

        if self.target:
            cmd.extend(["--target", self.target])

        if vars_payload:
            cmd.extend(["--vars", json.dumps(vars_payload)])

        logger.info("running dbt command", extra={"cmd": " ".join(cmd)})

        try:
            run_kwargs: dict[str, Any] = {
                "check": True,
                "timeout": DBT_COMMAND_TIMEOUT_SECONDS,
            }
            if dbt_env is not None:
                run_kwargs["env"] = dbt_env
            subprocess.run(cmd, **run_kwargs)
        except subprocess.TimeoutExpired:
            logger.exception(
                "dbt command timed out",
                extra={
                    "cmd": " ".join(cmd),
                    "timeout_seconds": DBT_COMMAND_TIMEOUT_SECONDS,
                },
            )
            raise

    @staticmethod
    def _parse_iso_date(
        value: str | date | None,
        *,
        option_name: str,
        env_name: str,
    ) -> date | None:
        if value is None:
            return None
        if isinstance(value, date):
            return value

        candidate = value.strip()
        if not candidate:
            return None

        try:
            return date.fromisoformat(candidate)
        except ValueError as exc:
            raise ValueError(
                f"Invalid {option_name} / {env_name} value {candidate!r}. Expected YYYY-MM-DD."
            ) from exc

    @classmethod
    def _resolve_selection_configuration(
        cls,
        *,
        mode: str | None,
        range_start_date: str | date | None,
        range_end_date: str | date | None,
    ) -> tuple[str, date | None, date | None]:
        selected_mode = (
            mode if mode is not None else os.getenv(DBT_RUN_SELECTION_MODE_ENV, "single")
        )
        normalized_mode = selected_mode.strip().lower()
        if normalized_mode not in {"single", "range"}:
            raise ValueError(
                f"--dbt-run-selection-mode / {DBT_RUN_SELECTION_MODE_ENV} must be 'single' or 'range'. "
                f"Received {selected_mode!r}."
            )

        start_value = (
            range_start_date
            if range_start_date is not None
            else os.getenv(DBT_RANGE_START_DATE_ENV)
        )
        end_value = (
            range_end_date
            if range_end_date is not None
            else os.getenv(DBT_RANGE_END_DATE_ENV)
        )
        start_date = cls._parse_iso_date(
            start_value,
            option_name="--dbt-range-start-date",
            env_name=DBT_RANGE_START_DATE_ENV,
        )
        end_date = cls._parse_iso_date(
            end_value,
            option_name="--dbt-range-end-date",
            env_name=DBT_RANGE_END_DATE_ENV,
        )

        if normalized_mode == "range":
            if start_date is None or end_date is None:
                raise ValueError(
                    "Range selection mode requires both --dbt-range-start-date and "
                    f"--dbt-range-end-date (or {DBT_RANGE_START_DATE_ENV}/{DBT_RANGE_END_DATE_ENV})."
                )
            if start_date > end_date:
                raise ValueError(
                    "Range selection mode requires start date <= end date. "
                    f"Received start={start_date.isoformat()} end={end_date.isoformat()}."
                )

        return normalized_mode, start_date, end_date

    def _vars_payload(
        self, *, run_id: str | None = None, run_date: date | None = None
    ) -> dict[str, str]:
        """Build dbt --vars payload for run metadata.

        Keys are omitted when values are not provided so dbt treats them as undefined.
        """
        payload: dict[str, str] = {
            "dbt_run_selection_mode": self.dbt_run_selection_mode,
        }

        if run_id:
            payload["run_id"] = run_id

        if run_date:
            payload["run_date"] = run_date.isoformat()

        if self.dbt_run_selection_mode == "range":
            assert self.dbt_range_start_date is not None
            assert self.dbt_range_end_date is not None
            payload["dbt_range_start_date"] = self.dbt_range_start_date.isoformat()
            payload["dbt_range_end_date"] = self.dbt_range_end_date.isoformat()

        return payload

    def run(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        """Run dbt models, passing run metadata as variables when provided."""
        vars_payload = self._vars_payload(run_id=run_id, run_date=run_date)
        vars_payload["raw_schema"] = self.raw_schema
        self._invoke(["run"], vars_payload=vars_payload or None)

    def test(self, *, run_id: str | None = None, run_date: date | None = None) -> None:
        """Run dbt tests, passing run metadata as variables when provided."""
        vars_payload = self._vars_payload(run_id=run_id, run_date=run_date)
        vars_payload["raw_schema"] = self.raw_schema
        self._invoke(["test"], vars_payload=vars_payload or None)


def _dsn_has_connect_timeout(dsn: str) -> bool:
    return bool(re.search(r"(?:^|\s|[?&])connect_timeout\s*=", dsn))


def _dsn_with_connect_timeout(dsn: str, timeout_seconds: int) -> str:
    if _dsn_has_connect_timeout(dsn):
        return dsn

    parsed = urlparse(dsn)
    if parsed.scheme in {"postgres", "postgresql"}:
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        query_pairs.append(("connect_timeout", str(timeout_seconds)))
        return urlunparse(parsed._replace(query=urlencode(query_pairs)))

    return f"{dsn} connect_timeout={timeout_seconds}"


def build_sources(raw_schema: str) -> list[SourceTableConfig]:
    """Declare which source tables feed the nightly pipeline.

    Each SourceTableConfig maps a source (application schema) table to a raw staging
    table and provides column/primary-key metadata for loading and deduplication.
    """
    return [
        SourceTableConfig(
            source_table="app.customers",
            raw_table=f"{raw_schema}.customers",
            columns=("customer_id", "email", "created_at", "updated_at"),
            primary_key=("customer_id",),
        ),
        SourceTableConfig(
            source_table="app.products",
            raw_table=f"{raw_schema}.products",
            columns=(
                "product_id",
                "sku",
                "unit_price",
                "is_active",
                "created_at",
                "updated_at",
            ),
            primary_key=("product_id",),
        ),
        SourceTableConfig(
            source_table="app.orders",
            raw_table=f"{raw_schema}.orders",
            columns=(
                "order_id",
                "customer_id",
                "status",
                "order_ts",
                "created_at",
                "updated_at",
            ),
            primary_key=("order_id",),
        ),
        SourceTableConfig(
            source_table="app.order_items",
            raw_table=f"{raw_schema}.order_items",
            columns=(
                "order_item_id",
                "order_id",
                "product_id",
                "quantity",
                "unit_price",
                "updated_at",
            ),
            primary_key=("order_item_id",),
            updated_at_column="updated_at",
        ),
        SourceTableConfig(
            source_table="app.inventory_movements",
            raw_table=f"{raw_schema}.inventory_movements",
            columns=(
                "movement_id",
                "product_id",
                "movement_ts",
                "delta_qty",
                "reason",
                "updated_at",
            ),
            primary_key=("movement_id",),
            updated_at_column="updated_at",
        ),
    ]


def _serialize_watermark(value: object) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return None if value is None else str(value)


def _normalize_last_pk(value: str | None) -> list[object]:
    if value in (None, ""):
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def _collect_watermarks(
    conn: psycopg2.extensions.connection,
    sources: Iterable[SourceTableConfig],
    raw_schema: str,
) -> dict[str, dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(
                sql.Identifier(raw_schema)
            )
        )
        cur.execute(
            sql.SQL(
                """
            CREATE TABLE IF NOT EXISTS {}.pipeline_state (
                source_table TEXT PRIMARY KEY,
                watermark TIMESTAMPTZ NOT NULL,
                last_pk TEXT,
                last_run_id TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
            ).format(sql.Identifier(raw_schema))
        )
    conn.commit()

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT source_table, watermark, last_pk FROM {}.pipeline_state;"
            ).format(sql.Identifier(raw_schema))
        )
        snapshot_rows = {
            row[0]: {
                "watermark": _serialize_watermark(row[1]),
                "last_pk": _normalize_last_pk(row[2]),
            }
            for row in cur.fetchall()
        }

    tracked_sources = {source.source_table for source in sources}
    watermarks: dict[str, dict[str, Any]] = {}
    for source_table in sorted(tracked_sources):
        state = snapshot_rows.get(source_table, {"watermark": None, "last_pk": []})
        watermarks[source_table] = {
            "watermark": state.get("watermark"),
            "last_pk": state.get("last_pk", []),
        }
    return watermarks


def _fetch_pipeline_run_record(
    conn: psycopg2.extensions.connection, run_id: str
) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT run_id, run_date, status, dbt_status, rows_loaded, row_counts, run_duration_ms, finished_at, run_source
            FROM raw.pipeline_runs
            WHERE run_id = %s
            LIMIT 1;
            """,
            (run_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "run_id": row[0],
        "run_date": row[1].isoformat() if row[1] else None,
        "status": row[2],
        "dbt_status": row[3],
        "rows_loaded": row[4] or {},
        "row_counts": row[5] or {},
        "run_duration_ms": row[6],
        "finished_at": row[7].isoformat() if row[7] else None,
        "run_source": row[8],
    }


def _has_real_success_evidence(existing_success: tuple[Any, ...]) -> bool:
    run_id = existing_success[0]
    rows_loaded = existing_success[4] or {}
    row_counts = existing_success[5] or {}
    run_duration_ms = existing_success[6]
    run_source = existing_success[8]

    has_non_empty_counts = bool(rows_loaded) or bool(row_counts)
    has_duration = run_duration_ms is not None
    is_nightly_source = run_source == "nightly"
    is_seed_placeholder = run_id == "seed"

    return (has_non_empty_counts or has_duration or is_nightly_source) and not (
        is_seed_placeholder and not is_nightly_source
    )


def _emit_summary(summary: dict[str, Any], summary_json_path: str | None) -> None:
    if summary_json_path:
        output_path = Path(summary_json_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
        )
    logger.info(
        "nightly pipeline structured output", extra={"nightly_summary": summary}
    )
    print(json.dumps(summary, sort_keys=True))


def _validate_dbt_invocation_configuration(*, skip_dbt: bool) -> None:
    """Fail fast when dbt execution is requested but no invocation strategy is available."""
    if skip_dbt:
        return
    if shutil.which("dbt") is None:
        raise SchedulerConfigError(
            "dbt execution is enabled, but local dbt CLI is unavailable. "
            "For scheduler mode use --skip-dbt and run dbt in the dedicated `dbt` compose service "
            "(for example: `docker compose exec dbt dbt build --project-dir . --profiles-dir .`)."
        )


def _parse_watermark_override_start(value: str | None, *, allow_future: bool) -> datetime | None:
    if value is None:
        return None

    candidate = value.strip()
    if not candidate:
        raise ValueError("--watermark-override-start must not be empty when provided")

    if candidate.endswith("Z"):
        candidate = f"{candidate[:-1]}+00:00"

    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(
            "Invalid --watermark-override-start format. Expected ISO timestamp, "
            "for example: --watermark-override-start 2024-01-01T00:00:00Z"
        ) from exc

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    normalized = parsed.astimezone(timezone.utc)
    if not allow_future and normalized > datetime.now(timezone.utc):
        raise ValueError(
            "--watermark-override-start cannot be in the future unless "
            "--allow-future-watermark-override is set. "
            "Remediation: choose a past/current UTC timestamp (for example "
            "--watermark-override-start 2024-01-01T00:00:00Z) or explicitly "
            "opt in with --allow-future-watermark-override."
        )

    return normalized


def _parse_watermark_override_tables(
    value: str | None, *, sources: Iterable[SourceTableConfig]
) -> list[str]:
    available_source_list = sorted(source.source_table for source in sources)
    available_sources = set(available_source_list)
    valid_sources_csv = ", ".join(available_source_list)
    if value is None:
        return available_source_list

    requested_tables = [table.strip() for table in value.split(",") if table.strip()]
    if not requested_tables:
        raise ValueError(
            "--watermark-override-tables must include at least one table when provided. "
            "Remediation: provide a comma-separated subset such as "
            "--watermark-override-tables app.customers,app.orders. "
            f"Valid values: {valid_sources_csv}."
        )

    unknown_tables = sorted(set(requested_tables) - available_sources)
    if unknown_tables:
        raise ValueError(
            f"Unknown --watermark-override-tables entries: {', '.join(unknown_tables)}. "
            "Remediation: remove unknown values and use only known source tables, "
            "for example --watermark-override-tables app.customers,app.orders. "
            f"Valid values: {valid_sources_csv}."
        )

    return sorted(set(requested_tables))


def _apply_watermark_override(
    conn: psycopg2.extensions.connection,
    *,
    raw_schema: str,
    source_tables: list[str],
    override_start: datetime,
    commit: bool = True,
) -> None:
    if not source_tables:
        return

    previous_values: dict[str, datetime] = {}
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT source_table, watermark FROM {}.pipeline_state WHERE source_table = ANY(%s);"
            ).format(sql.Identifier(raw_schema)),
            (source_tables,),
        )
        previous_values = {row[0]: row[1] for row in cur.fetchall()}

        cur.executemany(
            sql.SQL(
                """
                INSERT INTO {}.pipeline_state (source_table, watermark, last_pk, last_run_id, updated_at)
                VALUES (%s, %s, %s, NULL, now())
                ON CONFLICT (source_table)
                DO UPDATE SET
                    watermark = EXCLUDED.watermark,
                    last_pk = EXCLUDED.last_pk,
                    last_run_id = NULL,
                    updated_at = now();
                """
            ).format(sql.Identifier(raw_schema)),
            [(source_table, override_start, None) for source_table in source_tables],
        )
    if commit:
        conn.commit()

    logger.info(
        "applied watermark override",
        extra={
            "override_tables": source_tables,
            "watermark_override_start": override_start.isoformat(),
            "watermark_override_previous": {
                source_table: _serialize_watermark(previous_values.get(source_table))
                for source_table in source_tables
            },
            "watermark_override_new": {
                source_table: override_start.isoformat() for source_table in source_tables
            },
        },
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for running the nightly ELT pipeline."""
    parser = argparse.ArgumentParser(description="Run the nightly ELT pipeline.")
    parser.add_argument(
        "--dsn",
        default=DEFAULT_DSN,
        help=f"Postgres DSN (default: {DEFAULT_DSN})",
    )
    parser.add_argument(
        "--run-date",
        default=datetime.now(timezone.utc).date().isoformat(),
        help="Override run_date (YYYY-MM-DD). Default: today (UTC).",
    )
    parser.add_argument(
        "--allow-rerun",
        action="store_true",
        help="Allow re-running the pipeline for a run_date that already succeeded.",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional explicit run_id. If omitted, a UUID is generated.",
    )
    parser.add_argument(
        "--skip-dbt",
        action="store_true",
        help="Run extract/load only and skip dbt CLI execution.",
    )
    parser.add_argument(
        "--dbt-run-selection-mode",
        default=os.getenv(DBT_RUN_SELECTION_MODE_ENV, "single"),
        help="dbt run selection mode: single (default) or range.",
    )
    parser.add_argument(
        "--dbt-range-start-date",
        default=os.getenv(DBT_RANGE_START_DATE_ENV),
        help="Inclusive start date (YYYY-MM-DD) for dbt range mode.",
    )
    parser.add_argument(
        "--dbt-range-end-date",
        default=os.getenv(DBT_RANGE_END_DATE_ENV),
        help="Inclusive end date (YYYY-MM-DD) for dbt range mode.",
    )
    parser.add_argument(
        "--summary-json",
        default=None,
        help="Optional path to write structured run summary JSON.",
    )
    parser.add_argument(
        "--watermark-override-start",
        default=os.getenv("WATERMARK_OVERRIDE_START"),
        help="ISO timestamp override for pipeline_state watermark (controlled rewind).",
    )
    parser.add_argument(
        "--watermark-override-tables",
        default=os.getenv("WATERMARK_OVERRIDE_TABLES"),
        help="Optional comma-separated source tables to scope watermark override.",
    )
    parser.add_argument(
        "--allow-future-watermark-override",
        action="store_true",
        default=_env_truthy("ALLOW_FUTURE_WATERMARK_OVERRIDE"),
        help="Allow --watermark-override-start values in the future.",
    )
    return parser


def main_for_args(argv: list[str] | None = None) -> int:
    """Entry point for running the nightly ELT pipeline from an explicit argv list."""
    parser = build_parser()
    args = parser.parse_args() if argv is None else parser.parse_args(argv)
    _validate_dbt_invocation_configuration(skip_dbt=args.skip_dbt)
    configure_tracing_with_settings(settings.tracing)
    instrument_psycopg2_tracing()
    tracer = _get_pipeline_tracer()

    run_date = date.fromisoformat(args.run_date)
    requested_run_id = args.run_id or "auto"

    with _pipeline_span(
        tracer,
        "nightly_pipeline.run",
        attributes={
            "run_id": requested_run_id,
            "run_date": run_date.isoformat(),
            "skip_dbt": args.skip_dbt,
        },
    ):
        dsn = _dsn_with_connect_timeout(args.dsn, POSTGRES_CONNECT_TIMEOUT_SECONDS)
        conn = psycopg2.connect(dsn)
        try:
            raw_schema = settings.raw_schema
            sources = build_sources(raw_schema)
            pipeline = NightlyPipeline(
                conn,
                sources,
                raw_schema=raw_schema,
                watermark_schema=raw_schema,
                dbt_runner=(
                    None
                    if args.skip_dbt
                    else LocalDbtRunner(
                        project_dir=".",
                        profiles_dir=".",
                        raw_schema=raw_schema,
                        dbt_run_selection_mode=args.dbt_run_selection_mode,
                        dbt_range_start_date=args.dbt_range_start_date,
                        dbt_range_end_date=args.dbt_range_end_date,
                    )
                ),
            )

            pipeline.ensure_control_tables()
            watermarks_before = _collect_watermarks(conn, sources, raw_schema)

            override_start = _parse_watermark_override_start(
                args.watermark_override_start,
                allow_future=args.allow_future_watermark_override,
            )
            if override_start is not None:
                override_tables = _parse_watermark_override_tables(
                    args.watermark_override_tables,
                    sources=sources,
                )
                _apply_watermark_override(
                    conn,
                    raw_schema=raw_schema,
                    source_tables=override_tables,
                    override_start=override_start,
                )
                watermarks_before = _collect_watermarks(conn, sources, raw_schema)

            if not args.allow_rerun:
                with conn.cursor() as cur:
                    cur.execute(
                        sql.SQL(
                            """
                            SELECT run_id, run_date, status, dbt_status, rows_loaded, row_counts, run_duration_ms, finished_at, run_source
                            FROM {}.pipeline_runs
                            WHERE run_date = %s AND status = 'SUCCESS'
                            ORDER BY finished_at DESC NULLS LAST;
                            """
                        ).format(sql.Identifier(raw_schema)),
                        (run_date,),
                    )

                    success_rows = cur.fetchall()
                    existing_success = next(
                        (
                            success_row
                            for success_row in success_rows
                            if _has_real_success_evidence(success_row)
                        ),
                        None,
                    )
                    if existing_success:
                        existing_run_id = existing_success[0]
                        watermarks_after = _collect_watermarks(conn, sources, raw_schema)
                        summary = {
                            "run_id": existing_run_id,
                            "run_date": run_date.isoformat(),
                            "rows_loaded": existing_success[4] or {},
                            "watermark_before": watermarks_before,
                            "watermark_after": watermarks_after,
                            "final_status": "SKIPPED_ALREADY_SUCCESS",
                            "dbt_status": existing_success[3],
                            "skipped": True,
                            "pipeline_run_record": {
                                "run_id": existing_success[0],
                                "run_date": (
                                    existing_success[1].isoformat()
                                    if existing_success[1]
                                    else None
                                ),
                                "status": existing_success[2],
                                "dbt_status": existing_success[3],
                                "rows_loaded": existing_success[4] or {},
                                "row_counts": existing_success[5] or {},
                                "run_duration_ms": existing_success[6],
                                "finished_at": (
                                    existing_success[7].isoformat()
                                    if existing_success[7]
                                    else None
                                ),
                                "run_source": existing_success[8],
                            },
                        }
                        logger.info(
                            "skipping pipeline run; already successful for run_date",
                            extra={"run_date": run_date.isoformat()},
                        )
                        _emit_summary(summary, args.summary_json)
                        return 0

            result = pipeline.run(
                run_id=args.run_id, run_date=run_date, run_dbt=not args.skip_dbt
            )
            watermarks_after = _collect_watermarks(conn, sources, raw_schema)
            pipeline_run_record = _fetch_pipeline_run_record(conn, result.run_id)
            summary = {
                "run_id": result.run_id,
                "run_date": result.run_date.isoformat(),
                "rows_loaded": result.rows_loaded,
                "watermark_before": watermarks_before,
                "watermark_after": watermarks_after,
                "final_status": result.status,
                "dbt_status": result.dbt_status,
                "skipped": result.skipped,
                "pipeline_run_record": pipeline_run_record,
            }
            _emit_summary(summary, args.summary_json)

            logger.info(
                "nightly pipeline finished",
                extra={
                    "status": result.status,
                    "run_id": result.run_id,
                    "run_date": result.run_date.isoformat(),
                    "rows_loaded": result.rows_loaded,
                    "dbt_status": result.dbt_status,
                    "skipped": result.skipped,
                    "run_duration_ms": result.run_duration_ms,
                    "trace_id": result.trace_id,
                    "span_id": result.span_id,
                },
            )
        finally:
            conn.close()

        return 0

    return 0


def main() -> int:
    """Entry point for running the nightly ELT pipeline from the CLI."""
    return main_for_args()


if __name__ == "__main__":
    raise SystemExit(main())
