"""
Ok so this script serves as a helper around the Postgres control tables.
Remember the control tables are made up of:
- pipeline_state: per-source watermark + PK cursor (managed by change_capture.py)
- pipeline_runs: per-run metadata/status (managed by nightly_pipeline.py)

change_capture.py doesn’t really interact with other subsystems directly; it’s used by nightly_pipeline.py (and scripts like seed_app.py / run_nightly.py) to read/update the pipeline_state table and to fetch incremental rows.


Remember in our system we have 3 layers here:

1. Source data (Northwind or any upstream source) → loaded into raw entity tables (typically in a raw schema).
2. Pipeline transforms raw tables into app schema tables (curated/cleaned).
3. dbt models build analytics‑ready models on top of app schema (or sometimes directly from raw).

Where change capture applies
Change capture is used in the source → raw step. It pulls rows where the source table’s change column (by default updated_at) is newer than the stored watermark, with a PK cursor to break ties. Downstream steps (raw → app schema → dbt) consume the already‑captured raw data and don’t use the change_capture watermark directly.

“Minimal API” means it only exposes the smallest set of operations the pipeline needs:
- read the current watermark (+ optional PK cursor)
- update the watermark after a successful load
- fetch changed rows newer than the stored watermark

Key Idea: An API doesn’t have to be HTTP-focused. “API” just means a defined interface for interacting with a system—typically a set of operations, inputs, and outputs that abstracts underlying complexity. Common examples include:

- HTTP/REST or GraphQL APIs (GET/POST/PUT/DELETE, etc.).
- Library APIs (functions/classes you call directly in code).
- CLI APIs (commands and flags).
- RPC/gRPC APIs (remote procedure calls with defined schemas).
- Messaging/event APIs (publish/subscribe contracts).

 The core idea is a contracted interface—not necessarily HTTP.

The helpers intentionally avoid hardcoding schemas: they rely on the
caller to set the search_path (or pass a schema name) so they can be
used in tests and in different environments.

Quick reminder what is a watermark:
A watermark is the “last processed time” (usually an updated_at timestamp) for a given source table. It tells the pipeline where to resume on the next run so it only pulls new or changed rows.

Why it’s important:

- Incremental loads: It lets you avoid full reloads by fetching only rows with updated_at > watermark.
- Reliability: Without it, you can miss changes (if you skip too far) or reprocess everything (if you don’t track progress).
- Efficiency: Keeps ETL/ELT fast and cheap as data grows.
- Consistency: Combined with the PK cursor, it handles tie timestamps so you don’t skip or duplicate rows when multiple updates share the same updated_at.

In short, the watermark is the pipeline’s checkpoint for change capture.
"""

from __future__ import (  # Enables postponed evaluation of annotations so type hints are stored as strings, improving forward references and avoiding runtime import cycles. Also reduces typing-related overhead at import time in this module.
    annotations,
)

import json  # Used to serialize/deserialize last_pk to/from JSON text when storing and reading from pipeline_state (e.g., json.dumps, json.loads). This keeps PK cursors database-friendly.
from dataclasses import (  # Provides the @dataclass decorator used to define the immutable WatermarkRecord container. It auto-generates init/equality for watermark rows.
    dataclass,
)
from datetime import (  # Supplies datetime objects for watermarks and timezone.utc for normalization. Used throughout for UTC-aware timestamps.
    datetime,
    timezone,
)
from typing import (  # Type hints for records, return values, and optional PK cursors. Improves readability and static analysis of interfaces.
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from psycopg2 import (  # Uses psycopg2’s SQL composition helpers (sql.SQL, sql.Identifier, sql.Placeholder) to safely build dynamic queries and identifiers.
    sql,
)
from psycopg2.extensions import (
    connection as PgConnection,  # Provides a concrete connection type for type hints on functions/classes that accept a Postgres connection. It documents expected connection objects without affecting runtime behavior.
)

# Use a deterministic, timezone-aware starting watermark for new tables.
DEFAULT_WATERMARK = datetime(
    1970, 1, 1, tzinfo=timezone.utc
)  # remember # This is the baseline timestamp used when a table has no existing watermark. That makes the first incremental fetch behave like a full load (everything after 1970-01-01). You see it in:
# It's used in WatermarkStore.get_watermark() / get_watermark_cursor() when no row exists.
# fetch_changes() initialization via normalized = _normalize_watermark(watermark).
# The pipeline logic when it initializes or compares watermark values.


def _normalize_watermark(value: datetime) -> datetime:
    """
    Ensure all watermarks are timezone-aware UTC datetimes.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# this is used anywhere a timestamp has to be normalized to UTC to avoid timezone bugs
# - In WatermarkStore.update_watermark() (normalizes before persisting).
# - In fetch_changes() (normalizes the input watermark and any datetime values returned from the DB).
# -  In the pipeline logic (nightly_pipeline.py) when computing candidate watermarks and comparing timestamps.


def _identifier_from_name(name: str) -> sql.Composed:
    """
    Build a safe SQL identifier from an unquoted name.

    Supports:
      - "table"
      - "schema.table"

    Returns an Identifier that will render as:
      - "table"
      - "schema"."table"
    """
    parts = name.split(".")
    return sql.Identifier(*parts)


# It’s used to safely build SQL identifiers when callers pass either "table" or "schema.table":
# - In fetch_changes() to build the source table identifier.
# - In nightly_pipeline.py to qualify raw/source tables safely when creating tables, inserting data, etc.
# - In tests for table creation/cleanup.
# Quick reminder for what a SQL identifier is - read the doc in notes


# WatermarkRecord is just a typed, in-memory snapshot of a row from the pipeline_state control table (source_table, watermark, last_pk, last_run_id, updated_at). It doesn’t do any DB work itself; it’s only constructed when WatermarkStore.load_all() returns the full list of stored watermarks.
@dataclass(frozen=True)
class WatermarkRecord:
    source_table: str  # name of hte source table
    watermark: datetime  # last processed updated_at
    last_pk: Optional[
        Tuple[object, ...]
    ]  # serialized PK cursor for tie‑breaking on identical timestamps
    last_run_id: Optional[str]  # run metadata (optional)
    updated_at: datetime  # when the watermark row itself was updated


# WatermarkStore is the DB-facing wrapper that creates, reads, and updates the pipeline_state table:
# - ensure_table() creates/adjusts the control table.
# - get_watermark() or get_watermark_cursor() fetches the current checkpoint for a table, returning DEFAULT_WATERMARK / None if missing.
# - update_watermark() writes the new watermark (and optional PK cursor) after a successful load.
# - load_all() reads all rows and converts each row into a WatermarkRecord object for inspection/reporting.
# - WatermarkStore doesn’t “use” WatermarkRecord for normal reads/writes; it only produces them when listing all rows via load_all().


# How they interact in practice (flow)
# The pipeline asks WatermarkStore.get_watermark_cursor() for a table’s last processed watermark + last_pk.
# That value is passed into fetch_changes() (separate function in the same file) to pull only rows newer than the watermark (with PK tie‑breaks).
# After the pipeline finishes loading those rows, it calls WatermarkStore.update_watermark() to persist the new checkpoint.
# WatermarkRecord only appears if someone calls WatermarkStore.load_all() to list or inspect all current checkpoint rows.
# So: WatermarkStore manages persistence; WatermarkRecord is just the structured result of reading those persisted rows.
class WatermarkStore:
    """
    It’s a thin wrapper around the pipeline_state control table.
    Its purpose is to manage per-table incremental state:
    - Create the control table if missing (ensure_table)
    - Read watermarks (get_watermark, get_watermark_cursor)
    - Write/update watermarks (update_watermark)
    - List all watermarks (load_all)
    """

    # constructor stores:
    def __init__(
        self,
        conn: PgConnection,
        *,
        schema: Optional[str] = None,
        table_name: str = "pipeline_state",
    ) -> None:
        self.conn = conn  # the active Postgres Connection
        self.schema = schema  # optional schema to qualify pipeline_state
        self.table_name = (
            table_name  # defaults to "pipeline_state" but can be overridden
        )

    def _qualified_table(
        self,
    ) -> (
        sql.Composed
    ):  # builds a safe SQL identifier for the pipeline_state table, optionally schema‑qualified.
        if self.schema:
            return sql.Identifier(self.schema, self.table_name)
        # If self.schema is set, it returns something like "raw"."pipeline_state".
        return sql.Identifier(self.table_name)
        # If not, it returns "pipeline_state" and relies on the connection’s search_path.

    def ensure_table(self) -> None:
        """
        Create the pipeline_state table if it does not exist.

        Columns:
        - source_table TEXT primary key
        - watermark TIMESTAMPTZ not null
        - last_pk TEXT (serialized primary key cursor)
        - last_run_id TEXT (optional metadata)
        - updated_at TIMESTAMPTZ not null default now()
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    CREATE TABLE IF NOT EXISTS {tbl} (
                        source_table TEXT PRIMARY KEY,
                        watermark TIMESTAMPTZ NOT NULL,
                        last_pk TEXT,
                        last_run_id TEXT,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    );
                    """
                ).format(tbl=self._qualified_table())
            )
            cur.execute(
                sql.SQL(
                    "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS last_pk TEXT;"
                ).format(tbl=self._qualified_table())
            )
        self.conn.commit()

    def get_watermark(self, source_table: str) -> datetime:
        """
        Return the stored watermark for a table, or DEFAULT_WATERMARK if none exists.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT watermark FROM {tbl} WHERE source_table = %s;").format(
                    tbl=self._qualified_table()
                ),
                (
                    source_table,
                ),  # It reads only the watermark column for the given source_table.
            )
            row = cur.fetchone()
        return row[0].astimezone(timezone.utc) if row else DEFAULT_WATERMARK
        # If no row exists, it falls back to DEFAULT_WATERMARK, which effectively means “start from the beginning.”
        # The returned timestamp is normalized to UTC (astimezone(timezone.utc)) so downstream comparisons are consistent.

    def get_watermark_cursor(
        self, source_table: str
    ) -> tuple[datetime, Optional[Tuple[object, ...]]]:
        """
        Return the stored watermark and serialized primary key cursor for a table.
        What is a cursor?
        Typically in databases "cursor" usually means a DB engine object for iterating query results. But this code is using “cursor” to mean a resume checkpoint (specifically, the last primary‑key values processed at the watermark timestamp). So it’s more like “pagination cursor” or “resume token,” not a DB cursor object.
        Think of it like a bookmark:
        - Watermark = the timestamp of the last processed change.
        - Cursor (last_pk) = the primary key of the last row processed at that timestamp.
        Why both? If several rows have the same timestamp, the timestamp alone isn’t enough to know where you stopped. The cursor (last_pk) tells you “I already processed rows up to this PK at that time—start after that.”
        So when you see “cursor” in get_watermark_cursor(), it simply means “the saved primary key values that mark the last processed row.”
        How did we create a cursor?
        It’s created when the pipeline finishes a batch and calls WatermarkStore.update_watermark(...) with a last_pk value. That last_pk is the primary key tuple of the last row processed in that batch (typically the last row in the ordered results). The method serializes it to JSON and stores it in pipeline_state.last_pk. Later, get_watermark_cursor() reads and deserializes it back into a tuple.
        Is this standard practice?
        Yes—this is a common pattern for incremental loading when multiple rows can share the same timestamp. The combination of timestamp watermark + PK tie‑breaker is a standard, reliable way to avoid missing or duplicating rows. It’s often called a “composite cursor,” “resume token,” or “pagination cursor” in ETL/CDC systems, even though it’s not a DB cursor object.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "SELECT watermark, last_pk FROM {tbl} WHERE source_table = %s;"
                ).format(tbl=self._qualified_table()),
                (source_table,),
            )  # okay so this is a SQL query to select t he watermark and PK cursor (last_pk) from the source_table argument
            row = cur.fetchone()  # we then select the record we fetched
        if (
            not row
        ):  # if there is no record we return (DEFAULT_WATERMARK, None) - meaning start fres, no PK cursor.
            return DEFAULT_WATERMARK, None
        watermark, last_pk = row  # we creat a tuple here
        parsed_pk = tuple(json.loads(last_pk)) if last_pk else None
        if parsed_pk == ():
            parsed_pk = None
        # By default, the watermark/control table stores the last PK as JSON text,
        # e.g. last_pk = "[1011, 5]" for a composite key (order_id=1011, line_id=5).
        # This is because the last PK can be composite (one or more values), so JSON safely represents a list/tuple in a single text column.
        # When updating, the pipeline does json.dumps(list(last_pk)) to serialize the PK tuple into a JSON string.
        # Example: json.dumps(list((1011, 5))) -> "[1011, 5]" (a JSON string)
        # When reading via get_watermark_cursor, it does json.loads(last_pk) to restore the list.
        # Example: json.loads("[1011, 5]") -> [1011, 5], then tuple(...) -> (1011, 5)
        return (
            watermark.astimezone(timezone.utc),
            parsed_pk,
        )  # wenoramlize the timestamp attribute in watermark to UTC for consistent comparisons

    def update_watermark(
        self,
        source_table: str,
        watermark: datetime,
        run_id: Optional[str] = None,
        last_pk: Optional[Sequence[object]] = None,
    ) -> None:
        #
        """
        Upsert a watermark for the given source table.
        Upsert means “insert if it doesn’t exist, otherwise update.”
        So it replaces/overwrites the existing watermark row for that source_table, but only if a row already exists.
        Example of where this function is used:
        Inside schema/nightly_pipeline.py, after the pipeline successfully loads new rows for a source table, it updates the watermark so the next run starts from the latest processed row:
        """
        normalized = _normalize_watermark(
            watermark
        )  # normalize the provided watermark to UTC so comparisons stay consistent
        serialized_pk = (
            json.dumps(list(last_pk)) if last_pk is not None else None
        )  # if we have a PK cursor, serialize it to JSON text so it can be stored in the last_pk column
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                        INSERT INTO {tbl} (source_table, watermark, last_pk, last_run_id)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (source_table)
                        DO UPDATE SET
                            watermark = EXCLUDED.watermark,
                            last_pk = EXCLUDED.last_pk,
                            last_run_id = EXCLUDED.last_run_id,
                            updated_at = now();
                        """
                ).format(tbl=self._qualified_table()),
                (source_table, normalized, serialized_pk, run_id),
            )  # this is an UPSERT: if a row for source_table exists, update it; otherwise insert a new row
        self.conn.commit()  # commit the transaction so the updated watermark is persisted

    def load_all(self) -> List[WatermarkRecord]:
        """
        Return all stored watermarks.
        Example Usage:
        A reporting/diagnostics path that wants to show all current pipeline watermarks, e.g. an admin command or API endpoint that lists the current incremental state for every source table:
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT source_table, watermark, last_pk, last_run_id, updated_at
                    FROM {tbl}
                    ORDER BY source_table;
                    """
                ).format(tbl=self._qualified_table())
            )  # query every row in pipeline_state so we can inspect all current watermark state
            rows = cur.fetchall()  # fetch all rows at once (one row per source_table)

        # What does format do - format() here (psycopg2 SQL composition) lets us insert the table identifier produced by _qualified_table() into the SQL template safely.
        # _qualified_table() does not ensure the table exists. It only builds the identifier (the name of the table, optionally schema‑qualified) as a sql.Identifier.
        # A SQL identifier is the name of a database object (table, schema, column, index, etc.). In psycopg2, sql.Identifier(...) wraps that name so psycopg2 can quote and escape it correctly when building SQL.
        # So the outcome is:
        # - If a schema is set, it becomes "schema"."pipeline_state".
        # - If not, it becomes "pipeline_state".
        # - It’s safely quoted to prevent SQL injection and quoting errors.
        # That’s why format() is used: it injects the correct, schema‑qualified table name into the SQL template in a safe way.

        return [
            WatermarkRecord(
                source_table=row[0],  # the source table name being tracked
                watermark=row[1].astimezone(
                    timezone.utc
                ),  # normalize watermark to UTC for consistency
                last_pk=(
                    tuple(json.loads(row[2])) if row[2] else None
                ),  # deserialize last_pk JSON text (or None if empty)
                last_run_id=row[
                    3
                ],  # run id that last updated this watermark (if recorded)
                updated_at=row[4].astimezone(
                    timezone.utc
                ),  # when this watermark row was last updated, normalized to UTC
            )
            for row in rows
        ]


def fetch_changes(
    conn: PgConnection,  # open database connection used to run the SELECTs
    source_table: str,  # table (optionally schema-qualified) to read changes from
    watermark: datetime,  # last processed updated_at timestamp (checkpoint)
    last_pk: Optional[
        Sequence[object]
    ] = None,  # optional PK cursor for tie‑breaking when multiple rows share the same updated_at
    *,
    updated_at_column: str = "updated_at",  # name of the timestamp column used for incremental filtering/order
    primary_key: Sequence[str] = (
        "id",
    ),  # ordered PK column name(s); used for deterministic ordering/cursoring
    columns: Optional[
        Sequence[str]
    ] = None,  # optional list of columns to return; None/empty means “select *”
    limit: int = 10_000,  # page size per query; controls batch size when fetching incrementally
) -> List[
    Mapping[str, object]
]:  # list of row mappings (column name -> value) for the incremental changes'
    # What does Optional[Sequenece[Object]]=None mean:
    # - Optional[...] = "this can be the given type or None"
    # - Sequenece[object] == "a lis/tuple of values (any types)"
    # - None = default when caller doesn't pass it

    """
    A watermark is a checkpoint: it stores the latest updated_at timestamp that the pipeline has already processed for a given source table.
    When you run the pipeline again, you only want new or changed rows—so you query for rows where updated_at > watermark. That prevents:

    - Reprocessing the whole table every time
    - Missing changes (because you always continue from the last processed point)
    - Excess work as tables grow

    So fetch_changes() uses the watermark to pull only incremental changes since the last run.
    So this works by pulling the table we want to look at, and then using the watermark timestamp to get rows updated after the last run, and if multiple rows share the same timestamp, it uses the cursor (last_pk) to continue from the last processed primary key so it doesn’t reprocess earlier rows at that same time.
    Remember: each row has its own updated_at. The watermark is just the latest processed timestamp, and if multiple rows share that exact timestamp, we use last_pk to resume after the last processed row.
    """
    normalized = _normalize_watermark(
        watermark
    )  # normalize input watermark to UTC so comparisons are consistent

    pk_columns = list(
        primary_key
    )  # make a mutable list of PK columns so we can ensure they’re included in the select list for ordering/cursor handling; we accept a list because the PK may be composite (multiple fields).

    select_columns = (
        list(columns) if columns else []
    )  # start with explicit columns or empty list if caller wants all.

    # make sure primary key columns are always included in the select list
    # (we need PK values to build the cursor for tie-breaking)
    for pk_col in pk_columns:
        if pk_col not in select_columns:
            select_columns.append(
                pk_col
            )  # check that there are no primary key values missing

    # ensure the updated_at column is selected if the caller specified columns
    if select_columns and updated_at_column not in select_columns:
        select_columns.append(updated_at_column)

    # This line builds the SELECT clause safely of the main SQL query. If select_columns is empty/None, it uses * (all columns). If a list is provided, it joins the column names into a comma‑separated list of properly quoted identifiers using sql.Identifier, which prevents SQL injection and handles reserved words. We are applying this select_clause where in the code.
    select_clause = (
        sql.SQL("*")
        if not select_columns
        else sql.SQL(", ").join(sql.Identifier(c) for c in select_columns)
    )
    # Example 1 (no columns specified):
    #   select_columns = None
    #   select_clause = sql.SQL("*")
    #   SQL: SELECT * FROM my_table
    # Example 2 (specific columns):
    #   select_columns = ["id", "updated_at", "name"]
    #   select_clause = sql.SQL(", ").join(sql.Identifier(c) for c in select_columns)
    #   SQL: SELECT "id", "updated_at", "name" FROM my_table
    # So it either selects all columns or a safe, explicit list of columns.

    # safely build table identifier (supports "schema.table" or "table") - where is this used?
    table_ident = _identifier_from_name(source_table)
    # table_ident is inserted into the final SELECT ... FROM <table_ident> SQL statement so the table name is safely quoted (including schema-qualified names).

    # safely build identifier for the updated_at column - - where is this used?
    updated_ident = sql.Identifier(updated_at_column)
    # updated_ident is used in the WHERE clause (e.g., updated_at > %s or updated_at = %s) and in the ORDER BY to safely reference the timestamp column.

    # build comma-separated identifier list for PK columns (used in ORDER BY and cursor logic) - why are we doing this?
    pk_ident = sql.SQL(", ").join(sql.Identifier(col) for col in pk_columns)
    # pk_ident gives a safe, comma‑separated list of PK columns for SQL ordering and comparisons.

    # build a list of %s placeholders for PK comparison in SQL -
    pk_placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in pk_columns)
    # The way this variable works is that we run a for loop to create a placeholder (%s) per PK column
    # .SQL(",").join() joins these placeholders into %s,%s,%s
    # The placeholder list is then inserted into the composed SQL, so the query has “slots” (placeholders) for the actual PK values.
    # Later, the real PK values are passed separately via params, and pscyopg2 fills those placeholders safely.

    # initialize the cursor values used to page through results - why are we doing this?
    cursor_updated_at = normalized  # this is the current watermark. It’s used as the primary paging cursor.

    # cursor_pk is only needed to break ties when multiple rows share the same updated_at.
    cursor_pk: Optional[Tuple[object, ...]] = (
        tuple(last_pk) if last_pk is not None else None
    )  # optional PK cursor for tie-breaking.
    # Optional[Tuple[object, ...]] means cursor_pk is either:
    # - None, or
    # - a tuple of values (each value can be any type).
    # An example of this: last_pk = [10, "US"] -> cursor_pk = (10, "US")
    # tuple(last_pk) if last_pk is not None else None means:
    # - if last_pk was provided, it’s coerced to a tuple for consistent handling (the reason why we use a tuple again is the scenario where there are multiple primary keys)
    # - otherwise there’s no PK cursor.
    # Remember the last_pk is argument that passes in the beginning of the function and serves the purpose of the optional PK cursor for tie‑breaking when multiple rows share the same updated_at.
    # It's created in schema/nightly_pipeline.py when the pipeline processes a page of changes and then captures the PK values from the last row in that page:
    # if changes:
    # last_row = changes[-1]
    # latest_watermarks[source.source_table] = (
    #     _normalize_watermark(last_row[source.updated_at_column]),
    #     tuple(last_row[pk_col] for pk_col in source.primary_key),
    # )
    # Then those values are saved as last_pk when updating the watermark:
    # for table_name, (new_wm, new_pk) in latest_watermarks.items():
    #  self.watermarks.update_watermark(table_name, new_wm, run_id=run_id, last_pk=new_pk)
    # So last_pk is simply the tuple of primary-key values from the last row in the current batch (changes[-1]), built by iterating over source.primary_key.

    results: List[Dict[str, object]] = (
        []
    )  # collect all fetched rows across pages (each loop iteration runs a query with LIMIT)
    # Because fetching is done in pages/batches; results accumulates rows across iterations so the function returns all rows to the caller.
    # The caller assigns this to `changes` in schema/nightly_pipeline.py, which then gets loaded and used to compute last_pk.

    while True:
        params: List[object] = (
            []
        )  # ok and parameters are just the the actual values we inserting into the sql query right (and they replace hte placeholders.) They are empty here as we haven't added the names yet.
        if (
            cursor_pk is None
        ):  # ok so this block is we’re starting fresh with no PK cursor for tiebreaking, so the only filter is: updated_at > %s That means “give me rows strictly newer than the current watermark.This means we need to look at every record and find the exact point where it stops or something
            where_clause = sql.SQL("{updated_col} > %s").format(
                updated_col=updated_ident
            )
            # updated_at_column is the timestamp column used to decide “what’s new.”
            # Incremental filtering means: instead of re-reading the whole table every run,  we only fetch rows whose updated_at is newer than the last processed time (the watermark).
            # updated_ident = sql.Identifier(updated_at_column) safely formats the column name (proper quoting, handles reserved words) so it can be placed into the SQL text.
            # We insert the identifier into the WHERE clause, but keep the value as %s.
            # The actual watermark value (cursor_updated_at) is supplied later via params, which is safer and lets the driver handle typing/escaping.
            # The purpose of that line is to build the part of the query that filters by the timestamp, i.e., “only rows where <updated_at_column> is greater than the current cursor (cursor_updated_at).” It’s incremental filter that makes the query fetch only new rows since the last run.
            params.append(cursor_updated_at)
            # Append the current watermark (normalized to UTC) to the params list.
            # This value will be bound to the %s placeholder in the WHERE clause.
            # It tells the query “only return rows updated after this timestamp.”
            # Psycopg2 keeps the value separate from the SQL text for safety and correct typing.

        else:  # Here cursor_pk is known (we have watermark + PK tie-breaker).
            # This WHERE clause means:
            # 1) updated_at > watermark  -> definitely new rows
            # 2) OR updated_at == watermark AND PK > last PK -> rows at the same timestamp,
            #    but *after* the last row we processed (tie-breaker).
            where_clause = sql.SQL(
                "({updated_col} > %s) OR ({updated_col} = %s AND ({pk_cols}) > ({pk_placeholders}))"
            ).format(
                updated_col=updated_ident,
                pk_cols=pk_ident,
                pk_placeholders=pk_placeholders,
            )
            # updated_ident (updated_cols): a safely quoted identifier for the timestamp column
            #   Example: if the column name is updated_at, updated_ident becomes SQL-safe "updated_at".
            #
            # pk_ident (pk_cols): a safely quoted, comma-separated list of PK columns
            #   Example: if the PK is (order_id, line_id), pk_ident becomes "order_id, line_id".
            #
            # pk_placeholder (pk_placeholders): a comma-separated list of %s placeholders that matches the number of PK columns
            #   Example: for two PK columns, pk_placeholders becomes "%s, %s".
            #
            # The final SQL ends up like:
            # (updated_at > %s) OR (updated_at = %s AND (order_id, line_id) > (%s, %s))

            params.extend([cursor_updated_at, cursor_updated_at])
            # Not an error. The SQL uses the watermark twice:
            # - first for the ">" comparison
            # - second for the "=" comparison
            # (why can't we reuse it?) -> SQL placeholders are positional; each %s expects a value
            # in order. Even if the value is the same, you must supply it twice.

            params.extend(cursor_pk)
            # Also correct. This binds the PK values (tuple) to the (%s, %s, ...)
            # placeholders so we can compare "PK > last PK".

        # okay now we actually execute the query
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT {select_clause}
                    FROM {tbl}
                    WHERE {where_clause}
                    ORDER BY {updated_col} ASC, {pk_cols} ASC
                    LIMIT %s;
                    """
                ).format(
                    select_clause=select_clause,
                    tbl=table_ident,
                    where_clause=where_clause,
                    updated_col=updated_ident,
                    pk_cols=pk_ident,
                ),
                (*params, limit),
            )
            rows = cur.fetchall()
            description = cur.description
            #  In psycopg2, after you execute a query, the cursor exposes cursor.description, which is a sequence of column metadata objects (they’re provided by psycopg2, not created by us).#

            # -------------------------------------------------------------------
            # Explanation:
            # This SELECT pulls the next page of changes based on the composed where_clause (watermark + PK tie‑breaker).
            # The ORDER BY on updated_at then PK columns makes pagination deterministic and stable.
            # LIMIT enforces the batch size. Parameters are bound positionally:
            # - the watermark value is passed twice (for > and = comparisons)
            # - PK values fill the tuple placeholders
            # `rows` contains the current batch; `description` provides column metadata for downstream processing.
            # Example: if you select id, updated_at, name, then cursor.description might look like:
            #   (Column(name='id', type_code=..., ...),
            #    Column(name='updated_at', type_code=..., ...),
            #    Column(name='name', type_code=..., ...))
            # Those names are used to build column_names = ['id', 'updated_at', 'name'], which lets the next block
            # map each raw tuple row (e.g., (42, datetime(...), 'Alice')) into a dict:
            #   {'id': 42, 'updated_at': <dt>, 'name': 'Alice'}.
            # That mapping is the key handoff to the next code block, because it makes rows self-describing
            # and lets downstream logic access fields by name (e.g., last_row[updated_at_column]).
            # The query runs inside a while True loop. The loop stops when the page size is smaller than the limit,
            # which includes the “no rows” case (len(page_results) == 0) and the “last partial page” case.
            # So the flow is:
            # 1- Run the query.
            # 2- Fetch rows and build page_results.
            # 3- If len(page_results) < limit, break the loop.
            # 4- Otherwise, process rows, update cursor/watermark + PK, then loop again.
            # But the key idea is that rows  and description is just for one page of a table, not the entire table
            # --------------------------------------------------------------

        # Rows is the *current page* of results already filtered by watermark + PK cursor, not the entire table.

        # cursor.description is populated by psycopg2 after execute(); it’s a sequence of
        # column descriptor objects (one per selected column, in order). We extract the
        # .name from each descriptor so we can map tuple positions to column names.
        # This lets downstream code access fields by name (e.g., last_row[updated_at_column]
        # and PK values) instead of by index.
        column_names = [col.name for col in description]

        # Prepare an empty list to hold dicts for this page of results.  The type hint means each item is a dict mapping column names (str) to values (object). We fill this list by combining each row tuple with column_names, then extend the overall results list with it.
        # Keeping a per-page list also lets the loop detect the last page (len(page_results) < limit).
        page_results: List[Dict[str, object]] = []

        # Convert each tuple row into a dict keyed by column name, normalizing
        # datetime values to UTC for consistent downstream handling.
        for raw_row in rows:
            record: Dict[str, object] = {}
            for idx, col_name in enumerate(column_names):
                value = raw_row[idx]
                if isinstance(value, datetime):
                    record[col_name] = _normalize_watermark(value)
                else:
                    record[col_name] = value
            page_results.append(record)
            # ollect dicts for this page before merging into the full results list so
            # we can detect the last page (len(page_results) < limit) and return all rows.

        results.extend(page_results)
        if not page_results:
            break

        last_row = page_results[-1]
        cursor_updated_at = _normalize_watermark(last_row[updated_at_column])
        cursor_pk = tuple(last_row[pk_col] for pk_col in pk_columns)

        if len(page_results) < limit:
            break

    return results
