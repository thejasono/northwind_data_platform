from __future__ import annotations

import argparse
import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2 import sql

from app.core.config import local_development_database_dsn, settings
from app.observability import configure_logging
from scripts.pipeline import run_nightly

configure_logging()
logger = logging.getLogger(__name__)

DEFAULT_DSN = os.getenv(
    "DATABASE_URL",
    local_development_database_dsn(
        os.getenv("PROJECT_DATABASE_NAME", settings.project_database_name)
    ),
)


class BackfillResetError(RuntimeError):
    """Raised when backfill-reset input or execution is invalid."""


@dataclass(frozen=True)
class BackfillResetPlan:
    dsn: str
    raw_schema: str
    raw_tables: list[str]
    source_tables: list[str]
    start_date: date
    end_date: date
    reset_pipeline_state: bool
    pipeline_state_reset_to: datetime | None

    @property
    def delete_predicates(self) -> list[str]:
        start_literal = self.start_date.isoformat()
        end_literal = self.end_date.isoformat()
        return [
            "DELETE FROM "
            f"{table} WHERE run_date BETWEEN DATE '{start_literal}' "
            f"AND DATE '{end_literal}'"
            for table in self.raw_tables
        ]


@dataclass(frozen=True)
class BackfillResetSummary:
    deleted_rows: dict[str, int]
    pipeline_state_reset: dict[str, str]


def _parse_date(value: str | None, *, arg_name: str) -> date:
    if value is None or not value.strip():
        raise BackfillResetError(f"{arg_name} is required (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise BackfillResetError(
            f"{arg_name} must be a valid ISO date in YYYY-MM-DD format"
        ) from exc


def _resolve_all_tables(raw_schema: str) -> tuple[list[str], list[str]]:
    sources = run_nightly.build_sources(raw_schema)
    raw_tables = sorted(source.raw_table for source in sources)
    source_tables = sorted(source.source_table for source in sources)
    return raw_tables, source_tables


def _resolve_reset_timestamp(
    *, start_date: date, reset_pipeline_state: bool, reset_watermark_to: str | None
) -> datetime | None:
    if not reset_pipeline_state:
        if reset_watermark_to:
            raise BackfillResetError(
                "--reset-watermark-to requires --reset-pipeline-state."
            )
        return None
    if reset_watermark_to is None:
        return datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    return run_nightly._parse_watermark_override_start(
        reset_watermark_to,
        allow_future=False,
    )


def build_reset_plan(args: argparse.Namespace) -> BackfillResetPlan:
    raw_schema = getattr(args, "raw_schema", settings.raw_schema)
    raw_tables, source_tables = _resolve_all_tables(raw_schema)
    start_date = _parse_date(args.start_date, arg_name="START_DATE")
    end_date = _parse_date(args.end_date, arg_name="END_DATE")
    if end_date < start_date:
        raise BackfillResetError("END_DATE must be on or after START_DATE")

    reset_pipeline_state = bool(args.reset_pipeline_state)
    pipeline_state_reset_to = _resolve_reset_timestamp(
        start_date=start_date,
        reset_pipeline_state=reset_pipeline_state,
        reset_watermark_to=args.reset_watermark_to,
    )

    return BackfillResetPlan(
        dsn=args.dsn,
        raw_schema=raw_schema,
        raw_tables=raw_tables,
        source_tables=source_tables,
        start_date=start_date,
        end_date=end_date,
        reset_pipeline_state=reset_pipeline_state,
        pipeline_state_reset_to=pipeline_state_reset_to,
    )


def log_reset_plan(plan: BackfillResetPlan) -> None:
    logger.info(
        "backfill-reset resolved scope",
        extra={
            "raw_tables": plan.raw_tables,
            "source_tables": plan.source_tables,
            "start_date": plan.start_date.isoformat(),
            "end_date": plan.end_date.isoformat(),
            "reset_pipeline_state": plan.reset_pipeline_state,
            "pipeline_state_reset_to": (
                plan.pipeline_state_reset_to.isoformat()
                if plan.pipeline_state_reset_to
                else None
            ),
            "delete_predicates": plan.delete_predicates,
        },
    )
    print("[backfill-reset] raw_tables=" + ",".join(plan.raw_tables))
    print("[backfill-reset] source_tables=" + ",".join(plan.source_tables))
    print(
        "[backfill-reset] run_date_range="
        + f"{plan.start_date.isoformat()}..{plan.end_date.isoformat()}"
    )
    print(
        "[backfill-reset] reset_pipeline_state="
        + str(plan.reset_pipeline_state).lower()
    )
    if plan.pipeline_state_reset_to is not None:
        print(
            "[backfill-reset] pipeline_state_reset_to="
            + plan.pipeline_state_reset_to.isoformat()
        )
    for predicate in plan.delete_predicates:
        print(f"[backfill-reset] delete_predicate={predicate}")


def _delete_raw_rows(conn: Any, plan: BackfillResetPlan) -> dict[str, int]:
    deleted_rows: dict[str, int] = {}
    with conn.cursor() as cur:
        for raw_table in plan.raw_tables:
            schema_name, table_name = raw_table.split(".", 1)
            cur.execute(
                sql.SQL("DELETE FROM {}.{} WHERE run_date BETWEEN %s AND %s;").format(
                    sql.Identifier(schema_name), sql.Identifier(table_name)
                ),
                (plan.start_date, plan.end_date),
            )
            deleted_rows[raw_table] = cur.rowcount
    return deleted_rows


def _reset_pipeline_state(conn: Any, plan: BackfillResetPlan) -> dict[str, str]:
    if not plan.reset_pipeline_state or plan.pipeline_state_reset_to is None:
        return {}
    run_nightly._apply_watermark_override(
        conn,
        raw_schema=plan.raw_schema,
        source_tables=plan.source_tables,
        override_start=plan.pipeline_state_reset_to,
        commit=False,
    )
    return {
        source_table: plan.pipeline_state_reset_to.isoformat()
        for source_table in plan.source_tables
    }


def execute_backfill_reset(conn: Any, plan: BackfillResetPlan) -> BackfillResetSummary:
    try:
        deleted_rows = _delete_raw_rows(conn, plan)
        pipeline_state_reset = _reset_pipeline_state(conn, plan)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return BackfillResetSummary(
        deleted_rows=deleted_rows,
        pipeline_state_reset=pipeline_state_reset,
    )


def _emit_summary(
    *,
    plan: BackfillResetPlan,
    deleted_rows: dict[str, int] | None,
    pipeline_state_reset: dict[str, str] | None,
    summary_json_path: str | None,
    summary_only: bool,
) -> dict[str, Any]:
    summary = {
        "mode": "summary-only" if summary_only else "execute",
        "raw_tables": plan.raw_tables,
        "source_tables": plan.source_tables,
        "start_date": plan.start_date.isoformat(),
        "end_date": plan.end_date.isoformat(),
        "delete_predicates": plan.delete_predicates,
        "reset_pipeline_state": plan.reset_pipeline_state,
        "pipeline_state_reset_to": (
            plan.pipeline_state_reset_to.isoformat()
            if plan.pipeline_state_reset_to
            else None
        ),
        "deleted_rows": deleted_rows or {},
        "pipeline_state_reset": pipeline_state_reset or {},
    }
    if summary_json_path:
        output_path = Path(summary_json_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
        )
    print(json.dumps(summary, sort_keys=True))
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Delete all nightly raw run_date partitions for an inclusive range, "
            "optionally rewind matching pipeline state, and stop."
        )
    )
    parser.add_argument("--dsn", default=DEFAULT_DSN)
    parser.add_argument("--raw-schema", default=settings.raw_schema)
    parser.add_argument(
        "--start-date",
        required=True,
        help="Inclusive delete start date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end-date",
        required=True,
        help="Inclusive delete end date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--reset-pipeline-state",
        action="store_true",
        help="Reset pipeline_state watermarks for all nightly source tables.",
    )
    parser.add_argument(
        "--reset-watermark-to",
        default=None,
        help=(
            "Optional ISO timestamp override for pipeline_state reset; "
            "default is START_DATET00:00:00Z."
        ),
    )
    parser.add_argument(
        "--summary-json",
        default=None,
        help="Optional path to write structured summary JSON.",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Print resolved delete/reset scope without executing destructive steps.",
    )
    parser.add_argument(
        "--confirm-reset",
        action="store_true",
        help="Required for destructive execution.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    plan = build_reset_plan(args)
    log_reset_plan(plan)

    if args.summary_only:
        _emit_summary(
            plan=plan,
            deleted_rows=None,
            pipeline_state_reset=None,
            summary_json_path=args.summary_json,
            summary_only=True,
        )
        return 0

    if not args.confirm_reset:
        raise BackfillResetError(
            "Destructive backfill-reset requires --confirm-reset. "
            "Use --summary-only to preview."
        )

    dsn = run_nightly._dsn_with_connect_timeout(
        args.dsn, run_nightly.POSTGRES_CONNECT_TIMEOUT_SECONDS
    )
    conn = psycopg2.connect(dsn)
    try:
        summary = execute_backfill_reset(conn, plan)
    finally:
        conn.close()

    _emit_summary(
        plan=plan,
        deleted_rows=summary.deleted_rows,
        pipeline_state_reset=summary.pipeline_state_reset,
        summary_json_path=args.summary_json,
        summary_only=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
