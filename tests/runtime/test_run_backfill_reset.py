from __future__ import annotations

from argparse import Namespace
from datetime import date, datetime, timezone
from typing import Any

import pytest

from scripts.pipeline import run_backfill_reset, run_nightly


class _FakeCursor:
    def __init__(self, rowcounts: dict[str, int], fail_table: str | None = None):
        self.rowcounts = rowcounts
        self.fail_table = fail_table
        self.rowcount = -1
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        query_text = str(query)
        self.executed.append((query_text, tuple(params or ())))
        for table_name, rowcount in self.rowcounts.items():
            if table_name in query_text:
                if self.fail_table == table_name:
                    raise RuntimeError(f"delete failed for {table_name}")
                self.rowcount = rowcount
                return None
        self.rowcount = 0
        return None


class _FakeConnection:
    def __init__(self, rowcounts: dict[str, int], fail_table: str | None = None):
        self.cursor_obj = _FakeCursor(rowcounts, fail_table=fail_table)
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        return None


@pytest.fixture
def base_args() -> Namespace:
    return Namespace(
        dsn="postgresql://user:pass@localhost:5432/db",
        raw_schema="raw",
        start_date="2024-01-02",
        end_date="2024-01-03",
        reset_pipeline_state=False,
        reset_watermark_to=None,
        summary_json=None,
        summary_only=False,
        confirm_reset=True,
    )


def test_build_reset_plan_requires_window_bounds(base_args: Namespace):
    base_args.start_date = None
    with pytest.raises(run_backfill_reset.BackfillResetError, match="START_DATE"):
        run_backfill_reset.build_reset_plan(base_args)

    base_args.start_date = "2024-01-02"
    base_args.end_date = None
    with pytest.raises(run_backfill_reset.BackfillResetError, match="END_DATE"):
        run_backfill_reset.build_reset_plan(base_args)


def test_build_reset_plan_rejects_inverted_date_range(base_args: Namespace):
    base_args.start_date = "2024-01-04"
    base_args.end_date = "2024-01-03"

    with pytest.raises(
        run_backfill_reset.BackfillResetError,
        match="END_DATE must be on or after START_DATE",
    ):
        run_backfill_reset.build_reset_plan(base_args)


def test_build_reset_plan_selects_all_configured_tables(base_args: Namespace):
    plan = run_backfill_reset.build_reset_plan(base_args)
    expected_sources = run_nightly.build_sources("raw")

    assert plan.raw_tables == sorted(source.raw_table for source in expected_sources)
    assert plan.source_tables == sorted(
        source.source_table for source in expected_sources
    )


def test_log_reset_plan_prints_exact_delete_criteria(
    base_args: Namespace, capsys: pytest.CaptureFixture[str]
):
    plan = run_backfill_reset.build_reset_plan(base_args)

    run_backfill_reset.log_reset_plan(plan)

    output = capsys.readouterr().out
    assert "[backfill-reset] raw_tables=" in output
    assert (
        "DELETE FROM raw.customers WHERE run_date BETWEEN DATE "
        "'2024-01-02' AND DATE '2024-01-03'" in output
    )
    assert (
        "DELETE FROM raw.orders WHERE run_date BETWEEN DATE "
        "'2024-01-02' AND DATE '2024-01-03'" in output
    )


def test_delete_only_mode_deletes_expected_tables_and_range(base_args: Namespace):
    plan = run_backfill_reset.build_reset_plan(base_args)
    conn = _FakeConnection(
        {
            "customers": 2,
            "products": 3,
            "orders": 5,
            "order_items": 7,
            "inventory_movements": 11,
        }
    )

    deleted_rows = run_backfill_reset._delete_raw_rows(conn, plan)

    assert deleted_rows == {
        "raw.customers": 2,
        "raw.inventory_movements": 11,
        "raw.order_items": 7,
        "raw.orders": 5,
        "raw.products": 3,
    }
    assert conn.commits == 0
    assert conn.rollbacks == 0
    assert all(
        params == (date(2024, 1, 2), date(2024, 1, 3))
        for _, params in conn.cursor_obj.executed
    )


def test_reset_pipeline_state_touches_all_matching_source_tables(
    base_args: Namespace, monkeypatch: pytest.MonkeyPatch
):
    base_args.reset_pipeline_state = True
    plan = run_backfill_reset.build_reset_plan(base_args)
    conn = _FakeConnection({})
    captured: dict[str, Any] = {}

    def _fake_apply(conn_arg, *, raw_schema, source_tables, override_start, commit):
        captured["conn"] = conn_arg
        captured["raw_schema"] = raw_schema
        captured["source_tables"] = source_tables
        captured["override_start"] = override_start
        captured["commit"] = commit

    monkeypatch.setattr(
        run_backfill_reset.run_nightly, "_apply_watermark_override", _fake_apply
    )

    reset_summary = run_backfill_reset._reset_pipeline_state(conn, plan)

    assert captured["conn"] is conn
    assert captured["raw_schema"] == "raw"
    assert captured["source_tables"] == sorted(
        source.source_table for source in run_nightly.build_sources("raw")
    )
    assert captured["override_start"] == datetime(2024, 1, 2, tzinfo=timezone.utc)
    assert captured["commit"] is False
    assert reset_summary["app.customers"] == "2024-01-02T00:00:00+00:00"
    assert len(reset_summary) == len(run_nightly.build_sources("raw"))


def test_execute_backfill_reset_does_not_replay_or_run_dbt(
    monkeypatch: pytest.MonkeyPatch, base_args: Namespace
):
    plan = run_backfill_reset.build_reset_plan(base_args)
    conn = _FakeConnection(
        {
            "customers": 1,
            "products": 1,
            "orders": 1,
            "order_items": 1,
            "inventory_movements": 1,
        }
    )

    monkeypatch.setattr(
        run_backfill_reset.run_nightly,
        "main_for_args",
        lambda _argv: pytest.fail("replay should not run during backfill reset"),
    )
    monkeypatch.setattr(
        run_backfill_reset.run_nightly,
        "LocalDbtRunner",
        lambda **_kwargs: pytest.fail("dbt should not run during backfill reset"),
    )

    summary = run_backfill_reset.execute_backfill_reset(conn, plan)

    assert conn.commits == 1
    assert summary.pipeline_state_reset == {}
    assert summary.deleted_rows["raw.orders"] == 1


def test_delete_failure_rolls_back_transaction(base_args: Namespace):
    plan = run_backfill_reset.build_reset_plan(base_args)
    conn = _FakeConnection(
        {
            "customers": 1,
            "products": 1,
            "orders": 1,
            "order_items": 1,
            "inventory_movements": 1,
        },
        fail_table="orders",
    )

    with pytest.raises(RuntimeError, match="delete failed"):
        run_backfill_reset.execute_backfill_reset(conn, plan)

    assert conn.rollbacks == 1
    assert conn.commits == 0


def test_reset_failure_rolls_back_delete_transaction(
    monkeypatch: pytest.MonkeyPatch, base_args: Namespace
):
    base_args.reset_pipeline_state = True
    plan = run_backfill_reset.build_reset_plan(base_args)
    conn = _FakeConnection(
        {
            "customers": 1,
            "products": 1,
            "orders": 1,
            "order_items": 1,
            "inventory_movements": 1,
        }
    )

    monkeypatch.setattr(
        run_backfill_reset.run_nightly,
        "_apply_watermark_override",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("reset failed")),
    )

    with pytest.raises(RuntimeError, match="reset failed"):
        run_backfill_reset.execute_backfill_reset(conn, plan)

    assert conn.commits == 0
    assert conn.rollbacks == 1
