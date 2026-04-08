"""
Nightly ELT pipeline orchestration.

Implements the minimum viable steps described in the project spec:
- Extract: incremental changes by updated_at watermark per source table.
- Load: append to raw tables partitioned by run_id/run_date with idempotent keys.
- Transform + Validate: run dbt models and tests; failures mark the pipeline failed.
- Publish: on success, analytics consumers can rely on the refreshed models.

The pipeline stores watermarks and run metadata inside the raw schema so retries and
late-arriving changes are handled safely. Each run is recorded with run_id, run_ts,
row counts per source, and dbt status for downstream observability.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterator, Mapping, Optional, Protocol, Sequence, Tuple

from psycopg2 import sql
from psycopg2.extensions import connection as PgConnection
from psycopg2.extras import Json, execute_values

from app.observability import configure_logging, reset_request_id, set_request_id
from schema.change_capture import (
    DEFAULT_WATERMARK,
    WatermarkStore,
    _identifier_from_name,
    _normalize_watermark,
    fetch_changes,
)
from schema.data_governance import apply_payload_policies

configure_logging()  # configure logger settings
logger = logging.getLogger(
    __name__
)  # create a logger for the module, the results propagate back up to the root logger


def _get_pipeline_tracer():
    try:
        from opentelemetry import trace

        return trace.get_tracer("northwind.pipeline")
    except Exception:  # pragma: no cover - optional dependency
        return None


@contextmanager
def _span_scope(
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


def _json_default(value: object) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


class DbtRunner(Protocol):  # we created a dbtrunner class with two class methods.
    def run(
        self, *, run_id: Optional[str] = None, run_date: Optional[date] = None
    ) -> None: ...

    def test(
        self, *, run_id: Optional[str] = None, run_date: Optional[date] = None
    ) -> None: ...


# A Protocol defines the shape of an object (required methods/attributes and their types) that a function or class will accept. It’s for static checking—meaning the code is analyzed without running it—and it does not implement anything or change runtime behavior.
# A type checker (e.g., mypy, pyright) reads your type hints and flags mismatches before you run the code—for example, “this object doesn’t have .run()” or “wrong argument type.”
# Example:
# class DbtRunner(Protocol):
#   def run(self, *, run_id: Optional[str] = None, run_date: Optional[date] = None) -> None: ...
#   def test(self, *, run_id: Optional[str] = None, run_date: Optional[date] = None) -> None: ...
# This does not create a real dbt runner. It declares:
# “Any object passed where DbtRunner is expected must provide run(...) and test(...) with these signatures.”
# So in:
# class NightlyPipeline:
#   def __init__(..., dbt_runner: Optional[DbtRunner] = None):
#       ...
# This means: if dbt_runner is provided, the type checker will require that the object you pass has both run and test. That’s the contract.
# At runtime, nothing is enforced automatically—you still need to pass a compatible object (or you’ll crash when calling .run() / .test()).


@dataclass(frozen=True)
class SourceTableConfig:
    """Configuration for one incremental source table."""

    source_table: str
    raw_table: str
    columns: Sequence[str]
    updated_at_column: str = "updated_at"
    primary_key: Sequence[str] = ("id",)
    fetch_limit: int = 10_000
    # yep so we create this dataclass to declare which source tables feed the nightly pipeline. This objects maps maps a source (application schema) table to a raw staging table and provides column/primary-key metadata for loading and deduplication.


@dataclass(frozen=True)
class PipelineRunResult:
    status: str
    run_id: str
    run_date: date
    run_ts: datetime
    rows_loaded: Dict[str, int]
    dbt_status: Optional[str] = None
    row_counts: Optional[Dict[str, int]] = None
    run_duration_ms: Optional[int] = None
    trace_id: Optional[str] = None
    span_id: Optional[str] = None
    skipped: bool = False
    # Okay this stors the result of the pipeline as a dataclass object. This dataclass is constructed and returned by NightlyPipeline.run(...) (both on success and on the “already succeeded” short‑circuit). It isn’t persisted directly; instead, the run metadata is written to the pipeline_runs table via _record_completion(...). The returned object is for the caller to consume (e.g., a CLI, scheduler, or orchestrator).


class NightlyPipeline:
    def __init__(
        self,
        conn: PgConnection,
        sources: Sequence[
            SourceTableConfig
        ],  #  This is a type hint meaning “any ordered collection of SourceTableConfig objects” (e.g., list, tuple). It doesn’t force a specific container type; it just documents what the constructor expects.
        *,
        raw_schema: Optional[str] = None,
        watermark_schema: Optional[str] = None,
        dbt_runner: Optional[DbtRunner] = None,
        # and this is the nightlypipeline class. It contains the object that has the typical attributes (what is meant by sequence[sourcetableconfig] I don't get that?)
    ) -> None:
        self.conn = conn
        self.sources = list(
            sources
        )  # This converts whatever sequence you passed (tuple, list, etc.) into a concrete list. That allows in‑place list behavior and ensures the pipeline owns its own copy (so external mutation of the original sequence won’t affect it).
        self.raw_schema = raw_schema
        self.dbt_runner = dbt_runner
        self.watermarks = WatermarkStore(conn, schema=watermark_schema or raw_schema)

    def _qualified_pipeline_runs(
        self,
    ) -> (
        sql.Composed
    ):  #  Builds a schema‑qualified SQL identifier for the pipeline_runs table. If raw_schema is set, it returns raw_schema.pipeline_runs; otherwise it returns just pipeline_runs.
        if (
            self.raw_schema
        ):  # raw_schema is an optional string passed into NightlyPipeline.__init__ and stored on self.raw_schema. It represents the name of the Postgres schema where raw/control tables should live (e.g., raw, staging, etc.). If it is None, the pipeline uses unqualified table names (i.e., the default schema on the connection).
            return sql.Identifier(
                self.raw_schema, "pipeline_runs"
            )  # A schema‑qualified identifier includes both schema and table (e.g., raw.pipeline_runs). sql.Identifier(raw_schema, "pipeline_runs") represents that as a safe identifier object that psycopg2 can insert into SQL templates. When psycopg2 renders it, it becomes something like "raw"."pipeline_runs" (quoted as needed), which is functionally the same as raw.pipeline_runs in SQL. So in this case we are returning raw.pipeline_runs
        return sql.Identifier(
            "pipeline_runs"
        )  # and here we are returning pipeline_runs with no schema attached as this is the intentional fallback when raw_schema is None. In that case, the table name is unqualified, so Postgres resolves it using the connection’s default schema/search path (often public).

    def ensure_schemas(
        self,
    ) -> (
        None
    ):  #  If raw_schema is provided, it creates that schema in Postgres if it doesn’t already exist. If raw_schema is None, it does nothing.
        if (
            not self.raw_schema
        ):  # so if no string that represents the name of the postgres schema where the raw/control tables should live have been passed?
            return  # return (as it can't work right)
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(
                    sql.Identifier(self.raw_schema)
                )
            )  # else we create the schema
        self.conn.commit()  # and commit

    def ensure_control_tables(
        self,
    ) -> (
        None
    ):  # Ensures the schema exists, ensures the watermark control table exists (via self.watermarks.ensure_table()), and then creates/updates the pipeline_runs table and its expected columns (run_ts, dbt_status, row_counts, run_duration_ms, trace_id, span_id). This is idempotent and safe to call each run.
        self.ensure_schemas()  # check the schemas exist
        self.watermarks.ensure_table()  # this ensures taht the watermark control table exsists (pipeline_state)
        with self.conn.cursor() as cur:  # and here we create/updates the pipeline_runs table and its expected columns. This is idempotent (meaning that once its been copied over once, it does not run again). Just so we are clear the pipeline_runs table is a different table. To the seeding_metadata table, raw_eneity tables, pieplien control tables (which is technically the watermark tabel right). How many tables are there at thsi point.
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {tbl} (
                        run_id TEXT PRIMARY KEY,
                        run_date DATE NOT NULL,
                        status TEXT NOT NULL,
                        run_source TEXT,
                        run_ts TIMESTAMPTZ NOT NULL DEFAULT now(),
                        started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        finished_at TIMESTAMPTZ,
                        rows_loaded JSONB,
                        dbt_status TEXT,
                        error TEXT
                    );
                    """
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS run_ts TIMESTAMPTZ NOT NULL DEFAULT now();"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS dbt_status TEXT;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS row_counts JSONB;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS run_duration_ms BIGINT;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS trace_id TEXT;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS span_id TEXT;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS run_source TEXT;"
                ).format(tbl=self._qualified_pipeline_runs())
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {tbl}
                    SET run_source = CASE
                        WHEN run_id = 'seed' THEN 'seed'
                        ELSE 'nightly'
                    END
                    WHERE run_source IS NULL;
                    """
                ).format(tbl=self._qualified_pipeline_runs())
            )
        self.conn.commit()

    # the end result of ensure_control_table is that it finishes by itself, and we have two control tables:
    # 1. pipeline_state (watermark control table, created by WatermarkStore.ensure_table)
    # 2. pipeline_runs (run metadata table, created here)

    def _ensure_raw_table(
        self, source: SourceTableConfig, run_date: date
    ) -> (
        None
    ):  # It ensures the raw staging table exists for a given source table, and adds an index on run_date. It’s idempotent, so you can call it every run.
        raw_ident = _identifier_from_name(
            source.raw_table
        )  # Build a safe identifier for the raw table
        index_name = f"{source.raw_table.replace('.', '_')}_run_date_idx"  #  Build the index name
        with self.conn.cursor() as cur:  # Create the raw table (if missing)
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {tbl} (
                        run_id TEXT NOT NULL,
                        run_date DATE NOT NULL,
                        source_pk_hash TEXT NOT NULL,
                        payload JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL,
                        loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                        PRIMARY KEY (run_id, source_pk_hash, run_date)
                    ) PARTITION BY RANGE (run_date);
                    """
                ).format(tbl=raw_ident)
            )
            cur.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_partitioned_table p
                    JOIN pg_class c ON c.oid = p.partrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = %s
                      AND c.relname = %s
                );
                """,
                tuple(source.raw_table.split(".", 1)),
            )
            is_partitioned = bool(cur.fetchone()[0])

            if is_partitioned:
                partition_name = (
                    f"{source.raw_table.replace('.', '_')}_{run_date.strftime('%Y_%m')}"
                )
                partition_start = run_date.replace(day=1)
                if run_date.month == 12:
                    partition_end = date(run_date.year + 1, 1, 1)
                else:
                    partition_end = date(run_date.year, run_date.month + 1, 1)

                cur.execute(
                    sql.SQL(
                        """
                        CREATE TABLE IF NOT EXISTS {partition}
                        PARTITION OF {parent}
                        FOR VALUES FROM (%s) TO (%s);
                        """
                    ).format(
                        partition=sql.Identifier(partition_name),
                        parent=raw_ident,
                    ),
                    (partition_start, partition_end),
                )
            cur.execute(  # Create an index on run_date
                sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {tbl} (run_date);").format(
                    idx=sql.Identifier(index_name),
                    tbl=raw_ident,
                )
            )
        self.conn.commit()
        # _ensure_raw_table is used inside NightlyPipeline.run(...), in the loop over self.sources. So it runs once per configured SourceTableConfig at the start of each pipeline run, right before fetching changes and loading raw rows.

    def _begin_run(self, run_id: str, run_date: date) -> tuple[
        bool,
        datetime,
        Optional[str],
        Optional[dict],
        Optional[int],
        Optional[str],
        Optional[str],
    ]:  # this funciton is called inside NightlyPipeline.run(...) right after control tables are ensured:
        # So its job is to gate the run:
        # If the run already succeeded, run() returns early (skipped).
        # Otherwise, it marks/creates a RUNNING record and continues.

        run_ts = datetime.now(timezone.utc)
        with self.conn.cursor() as cur:  # It looks up the run in pipeline_runs by querying the run_id
            cur.execute(
                sql.SQL(
                    "SELECT status, run_ts, dbt_status, row_counts, run_duration_ms, trace_id, span_id FROM {tbl} WHERE run_id = %s;"
                ).format(tbl=self._qualified_pipeline_runs()),
                (run_id,),
            )
            row = cur.fetchone()
            if row and row[0] == "SUCCESS":
                # If a row exists and status is SUCCESS. It does not start a new run Instead it returns:
                # False (meaning “don’t run”), the previously stored run metadata (run_ts, dbt_status, row_counts, etc.)
                # That’s how it avoids rerunning a pipeline that already succeeded.
                self.conn.commit()
                existing_run_ts = row[1] or run_ts
                existing_dbt_status = row[2] if len(row) > 2 else None
                row_counts = row[3] if len(row) > 3 else None
                run_duration = row[4] if len(row) > 4 else None
                trace_id = row[5] if len(row) > 5 else None
                span_id = row[6] if len(row) > 6 else None
                return (
                    False,
                    existing_run_ts,
                    existing_dbt_status or "SUCCESS",
                    row_counts,
                    run_duration,
                    trace_id,
                    span_id,
                )

            if (
                row
            ):  # If a row exists but is not SUCCESS. It resets that row to “RUNNING”:and  sets status, resets started_at, clears finsihed_at, rows_loaded, error, updated run_date, run_ts and clears dbt_status
                cur.execute(
                    sql.SQL(
                        "UPDATE {tbl} SET status = 'RUNNING', started_at = now(), finished_at = NULL, rows_loaded = NULL, error = NULL, run_date = %s, run_ts = %s, dbt_status = NULL, run_source = 'nightly' WHERE run_id = %s;"
                    ).format(tbl=self._qualified_pipeline_runs()),
                    (run_date, run_ts, run_id),
                )  # This effectively re‑starts a previously failed/incomplete run.
            else:  # In this condition no row exists. So it inserts a new run row with status = 'RUNNING'.
                cur.execute(
                    sql.SQL(
                        "INSERT INTO {tbl} (run_id, run_date, run_ts, status, started_at, run_source) VALUES (%s, %s, %s, 'RUNNING', now(), 'nightly');"
                    ).format(tbl=self._qualified_pipeline_runs()),
                    (run_id, run_date, run_ts),
                )
        self.conn.commit()  # it then commits and returns a tpublic containing (should_run, run_ts, dbt_status, row_counts, run_duration_ms, trace_id, span_id)
        return True, run_ts, None, None, None, None, None
        # where is this used  - It’s called inside NightlyPipeline.run(...) right after control tables are ensured:

    def _record_completion(
        self,
        run_id: str,
        status: str,
        rows_loaded: Mapping[str, int],
        dbt_status: Optional[str],
        error: Optional[str] = None,
        row_counts: Optional[Mapping[str, int]] = None,
        run_duration_ms: Optional[int] = None,
        trace_id: Optional[str] = None,
        span_id: Optional[str] = None,
    ) -> None:
        # Okay this updates the pipeline_runs row for the given run_id.
        # Sets final run metadata:
        # Commits the transaction so the run summary is persisted.
        # It’s the method that finalizes the run record in pipeline_runs.
        # Where it is used - It’s called in both the success and failure paths inside NightlyPipeline.run(...):
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {tbl}
                    SET status = %s,
                        finished_at = now(),
                        rows_loaded = %s,
                        row_counts = %s,
                        dbt_status = %s,
                        error = %s,
                        run_duration_ms = %s,
                        trace_id = %s,
                        span_id = %s
                    WHERE run_id = %s;
                    """
                ).format(tbl=self._qualified_pipeline_runs()),
                (
                    status,
                    Json(rows_loaded),
                    Json(row_counts) if row_counts is not None else None,
                    dbt_status,
                    error,
                    run_duration_ms,
                    trace_id,
                    span_id,
                    run_id,
                ),
            )
        self.conn.commit()

    # quick reminder on static vs normal method
    # Normal instance method (e.g. def foo(self, ...)):
    # -  Receives the instance (self) automatically.
    # - Can access and modify instance state (self.conn, self.raw_schema, etc.).

    # Static method (@staticmethod):
    # - Does not receive self or cls automatically.
    # - It’s just a function namespaced inside the class.
    # - Use when the method doesn’t need instance state.

    @staticmethod
    def _pk_hash(row: Mapping[str, object], pk_columns: Sequence[str]) -> str:
        pk_values = [row.get(col) for col in pk_columns]
        serialized = json.dumps(
            pk_values, separators=(",", ":"), ensure_ascii=False, default=str
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    # This function creates a stable, determinstic key per row (used to build a unique hash surrogate for the raw table primary key)
    # where is it used - inside _load_raw_rows(...) when preparing rows:
    # This becomes the source_pk_hash column in the raw table.

    @staticmethod
    def _current_trace_ids() -> tuple[Optional[str], Optional[str]]:
        try:
            from opentelemetry import trace

            # what is opentelemetry and why use it here
            # OpenTelemetry is a standard instrumentation library for distributed tracing (and metrics/logs). It lets you attach a trace ID and span ID to work happening in your app so you can follow a request across services.
            # Why needed here:
            # The pipeline writes run metadata into pipeline_runs. By capturing trace_id and span_id, you can correlate a specific pipeline run with traces in your observability system (e.g., Jaeger, Honeycomb, Datadog). That makes debugging much easier.

            span = (
                trace.get_current_span()
            )  # It returns the currently active span in the OpenTelemetry context for this thread/task.
            # why is this important -
            context = span.get_span_context()  # current context
            # why are these important - A span context contains the identifiers that define the trace:
            # - trace_id: global ID for the entire request/workflow.
            # - span_id: ID for the current span.

            if context and getattr(context, "trace_id", 0):
                trace_id = f"{context.trace_id:032x}"
                span_id = f"{context.span_id:016x}"
                return trace_id, span_id
        except Exception:  # pragma: no cover - optional dependency
            return None, None
        return None, None
        # If anything fails or tracing isn’t configured, returns (None, None).

    def _load_raw_rows(
        self,
        source: SourceTableConfig,
        rows: Sequence[Mapping[str, object]],
        run_id: str,
        run_date: date,
    ) -> int:
        # Okay this is the acutal loader for raw/staging tables
        # It's used inside NightlyPipeline.run(...) for each source:
        # - inserted = self._load_raw_rows(source, changes, run_id, run_date)
        # - rows_loaded[source.raw_table] = inserted
        # So it’s the actual loader for raw/staging tables.
        if not rows:  # Early exit if no rows
            return 0

        prepared = []  # Prepare data for bulk insert:
        # - Build a payload dict with only the configured columns.
        # - Compute updated_at (normalized watermark timestamp; if missing/not a datetime, it uses DEFAULT_WATERMARK).
        for row in rows:
            payload = {col: row[col] for col in source.columns}
            payload = apply_payload_policies(source.source_table, payload)
            updated_at = (
                _normalize_watermark(row[source.updated_at_column])
                if isinstance(row[source.updated_at_column], datetime)
                else DEFAULT_WATERMARK
            )
            # Build a tuple of values
            prepared.append(
                (
                    run_id,
                    run_date,
                    self._pk_hash(row, source.primary_key),
                    Json(
                        payload,
                        dumps=lambda value: json.dumps(value, default=_json_default),
                    ),
                    updated_at,
                )
            )
        raw_ident = _identifier_from_name(source.raw_table)
        with self.conn.cursor() as cur:
            # use execute_values to bulk insert into the raw table
            execute_values(
                cur,
                sql.SQL(
                    """
                    INSERT INTO {tbl} (run_id, run_date, source_pk_hash, payload, updated_at)
                    VALUES %s
                    ON CONFLICT DO NOTHING
                    RETURNING 1;
                    """
                    # ON CONFLICT ensures idempotency per run (no duplicate source_pk_hash for the same run_id).
                    # RETURNING 1 lets it count how many rows were actually inserted.
                ).format(tbl=raw_ident),
                prepared,
            )
            inserted = len(cur.fetchall())  # Return the number of inserted rows
        return inserted

    def run(
        self,
        run_id: Optional[str] = None,
        run_date: Optional[date] = None,
        run_dbt: bool = True,
    ) -> PipelineRunResult:
        if not self.sources:
            raise ValueError(
                "At least one source table must be configured"
            )  # No source tables configured → hard fail.

        run_id = run_id or str(uuid.uuid4())
        run_date = run_date or datetime.now(timezone.utc).date()
        start_perf = time.perf_counter()
        # set the defaults

        self.ensure_control_tables()
        # ensure that control tables exist

        (
            should_run,
            run_ts,
            previous_dbt_status,
            previous_counts,
            previous_duration,
            prev_trace,
            prev_span,
        ) = self._begin_run(run_id, run_date)
        if not should_run:
            return PipelineRunResult(
                status="SUCCESS",
                run_id=run_id,
                run_date=run_date,
                run_ts=run_ts,
                rows_loaded=previous_counts or {},
                row_counts=previous_counts or {},
                run_duration_ms=previous_duration,
                trace_id=prev_trace,
                span_id=prev_span,
                dbt_status=previous_dbt_status or "SUCCESS",
                skipped=True,
            )
        # Begin ro skip run:
        # If already SUCCESS, it returns early with skipped=True.
        # Otherwise it marks the run as RUNNING.

        latest_watermarks: Dict[str, Tuple[datetime, Tuple[object, ...]]] = {}
        rows_loaded: Dict[str, int] = {}
        dbt_status: Optional[str] = None
        tracer = _get_pipeline_tracer()
        token = set_request_id(run_id)
        # Ok and initialize some variabels that will be filled in as the run proceeds:
        # - latest_watermarks: starts empty, then gets populated with the newest watermark + PK cursor per source table (used to update pipeline_state after a successful run).
        # - rows_loaded: starts empty, then stores how many rows were loaded into each raw table.
        # - dbt_status: starts as None, then set to "SUCCESS" if dbt run/test complete.
        # - token = set_request_id(run_id): sets a request/run ID in the logging/observability context so logs and trace metadata can be correlated to this run. The token is later used to reset that context in finally.

        try:
            logger.info(
                "starting pipeline run",
                extra={"run_id": run_id, "run_date": run_date.isoformat()},
            )
            # extract + load source:
            # Ok now for each source we ensure that:
            # - Ensure raw table exists (_ensure_raw_table)
            # - Fetch incremental changes via fetch_changes using watermarks
            # - Record latest watermark candidates
            # - Load raw rows (_load_raw_rows)
            # - Track rows_loaded per raw table

            for source in self.sources:
                with _span_scope(
                    tracer,
                    "nightly_pipeline.extract_load_source",
                    attributes={
                        "source_table": source.source_table,
                        "raw_table": source.raw_table,
                    },
                ) as source_span:
                    try:
                        self._ensure_raw_table(source, run_date)
                        current_wm, current_pk = self.watermarks.get_watermark_cursor(
                            source.source_table
                        )
                        changes = fetch_changes(
                            self.conn,
                            source.source_table,
                            watermark=current_wm,
                            last_pk=current_pk,
                            updated_at_column=source.updated_at_column,
                            primary_key=source.primary_key,
                            columns=source.columns,
                            limit=source.fetch_limit,
                        )

                        if changes:
                            last_row = changes[-1]
                            latest_watermarks[source.source_table] = (
                                _normalize_watermark(last_row[source.updated_at_column]),
                                tuple(last_row[pk_col] for pk_col in source.primary_key),
                            )

                        inserted = self._load_raw_rows(source, changes, run_id, run_date)
                        rows_loaded[source.raw_table] = inserted
                        if source_span is not None:
                            source_span.set_attribute("rows_loaded", inserted)
                            source_span.set_attribute("status", "success")
                        logger.info(
                            "loaded raw rows",
                            extra={
                                "run_id": run_id,
                                "source": source.source_table,
                                "raw_table": source.raw_table,
                                "rows": inserted,
                            },
                        )
                    except Exception:
                        if source_span is not None:
                            source_span.set_attribute("status", "failed")
                        raise

            self.conn.commit()

            if run_dbt:
                if not self.dbt_runner:
                    raise RuntimeError(
                        "dbt step is enabled but no dbt runner strategy is configured. "
                        "Use an invocation-capable runner or run ingestion with --skip-dbt and trigger dbt separately."
                    )
                has_fresh_rows = any(count > 0 for count in rows_loaded.values())
                dbt_run_id = run_id if has_fresh_rows else None
                dbt_run_date = run_date if has_fresh_rows else None
                with _span_scope(
                    tracer, "nightly_pipeline.dbt.run", attributes={"status": "started"}
                ) as dbt_run_span:
                    try:
                        self.dbt_runner.run(run_id=dbt_run_id, run_date=dbt_run_date)
                        if dbt_run_span is not None:
                            dbt_run_span.set_attribute("status", "success")
                    except Exception:
                        if dbt_run_span is not None:
                            dbt_run_span.set_attribute("status", "failed")
                        raise
                with _span_scope(
                    tracer, "nightly_pipeline.dbt.test", attributes={"status": "started"}
                ) as dbt_test_span:
                    try:
                        self.dbt_runner.test(run_id=dbt_run_id, run_date=dbt_run_date)
                        if dbt_test_span is not None:
                            dbt_test_span.set_attribute("status", "success")
                    except Exception:
                        if dbt_test_span is not None:
                            dbt_test_span.set_attribute("status", "failed")
                        raise
                dbt_status = "SUCCESS"
            else:
                dbt_status = "SKIPPED"

            # update the watermarks (Updates pipeline_state with latest updated_at + PK cursor for each source.)
            for table_name, (new_wm, new_pk) in latest_watermarks.items():
                self.watermarks.update_watermark(
                    table_name, new_wm, run_id=run_id, last_pk=new_pk
                )

            run_duration_ms = round((time.perf_counter() - start_perf) * 1000)
            trace_id, span_id = self._current_trace_ids()
            # record completion by computing duraiton + trace IDs, calls "_record_completion(...) with SUCCESS, Logs, and Return PipelineRunResult"
            self._record_completion(
                run_id,
                "SUCCESS",
                rows_loaded,
                dbt_status,
                row_counts=rows_loaded,
                run_duration_ms=run_duration_ms,
                trace_id=trace_id,
                span_id=span_id,
            )
            logger.info(
                "pipeline run succeeded",
                extra={
                    "run_id": run_id,
                    "run_date": run_date.isoformat(),
                    "rows_loaded": rows_loaded,
                    "dbt_status": dbt_status,
                    "run_duration_ms": run_duration_ms,
                    "trace_id": trace_id,
                    "span_id": span_id,
                },
            )
            return PipelineRunResult(
                status="SUCCESS",
                run_id=run_id,
                run_date=run_date,
                run_ts=run_ts,
                rows_loaded=rows_loaded,
                dbt_status=dbt_status,
                row_counts=rows_loaded,
                run_duration_ms=run_duration_ms,
                trace_id=trace_id,
                span_id=span_id,
            )

        # If any exception occurs:
        # Rollback transaction
        # Compute duration + trace IDs
        # Call _record_completion(...) with FAILED
        # Log exception
        # Re‑raise error
        except Exception as exc:  # noqa: BLE001
            self.conn.rollback()
            failure_dbt_status = dbt_status or "FAILED"
            run_duration_ms = round((time.perf_counter() - start_perf) * 1000)
            trace_id, span_id = self._current_trace_ids()
            self._record_completion(
                run_id,
                "FAILED",
                rows_loaded,
                failure_dbt_status,
                str(exc),
                row_counts=rows_loaded,
                run_duration_ms=run_duration_ms,
                trace_id=trace_id,
                span_id=span_id,
            )
            logger.exception(
                "pipeline run failed",
                extra={
                    "run_id": run_id,
                    "run_date": run_date.isoformat(),
                    "rows_loaded": rows_loaded,
                    "run_duration_ms": run_duration_ms,
                    "trace_id": trace_id,
                    "span_id": span_id,
                },
            )
            raise
        finally:
            reset_request_id(token)  # then reset logging/request context
