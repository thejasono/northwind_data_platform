import subprocess
from argparse import Namespace
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from scripts.pipeline import run_nightly


class _FakeConnection:
    def close(self):
        return None


class _FakePipeline:
    def __init__(self, *_args, **_kwargs):
        return None

    def ensure_control_tables(self):
        return None

    def run(self, *, run_id, run_date, run_dbt):
        return SimpleNamespace(
            run_id=run_id or "run-123",
            run_date=run_date,
            rows_loaded={"raw.customers": 3},
            status="SUCCESS",
            dbt_status="SUCCESS" if run_dbt else "SKIPPED",
            skipped=False,
            run_duration_ms=10,
            trace_id=None,
            span_id=None,
        )


class _FakeCursor:
    def __init__(self, success_rows):
        self._success_rows = success_rows

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, *_args, **_kwargs):
        return None

    def fetchall(self):
        return list(self._success_rows)


class _FakeConnectionWithCursor(_FakeConnection):
    def __init__(self, success_rows):
        self._success_rows = success_rows

    def cursor(self):
        return _FakeCursor(self._success_rows)


class _TrackingPipeline(_FakePipeline):
    run_called = False

    def run(self, *, run_id, run_date, run_dbt):
        _TrackingPipeline.run_called = True
        return super().run(run_id=run_id, run_date=run_date, run_dbt=run_dbt)


def _run_main_for_skip_guard(monkeypatch, success_rows):
    _TrackingPipeline.run_called = False
    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=False,
            run_id="scheduled-run",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start=None,
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(
        run_nightly.psycopg2,
        "connect",
        lambda _dsn, **_kwargs: _FakeConnectionWithCursor(success_rows),
    )
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _TrackingPipeline)
    monkeypatch.setattr(
        run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {}
    )
    monkeypatch.setattr(
        run_nightly,
        "_fetch_pipeline_run_record",
        lambda *_args, **_kwargs: {"status": "SUCCESS"},
    )
    monkeypatch.setattr(run_nightly, "_emit_summary", lambda *_args, **_kwargs: None)

    return run_nightly.main(), _TrackingPipeline.run_called


def test_main_seed_success_placeholder_does_not_skip(monkeypatch):
    exit_code, run_called = _run_main_for_skip_guard(
        monkeypatch,
        [
            (
                "seed",
                date(2024, 1, 2),
                "SUCCESS",
                "SKIPPED",
                {},
                {},
                None,
                datetime(2024, 1, 2, tzinfo=timezone.utc),
                "seed",
            )
        ],
    )

    assert exit_code == 0
    assert run_called is True


def test_main_real_success_for_same_date_skips(monkeypatch):
    exit_code, run_called = _run_main_for_skip_guard(
        monkeypatch,
        [
            (
                "nightly-123",
                date(2024, 1, 2),
                "SUCCESS",
                "SUCCESS",
                {"raw.orders": 15},
                {"raw.orders": 15},
                2100,
                datetime(2024, 1, 2, tzinfo=timezone.utc),
                "nightly",
            )
        ],
    )

    assert exit_code == 0
    assert run_called is False


def test_main_failed_run_for_same_date_retries(monkeypatch):
    exit_code, run_called = _run_main_for_skip_guard(monkeypatch, [])

    assert exit_code == 0
    assert run_called is True


def test_local_dbt_runner_timeout_failure_is_surfaced(monkeypatch, caplog):
    runner = run_nightly.LocalDbtRunner(raw_schema="raw")

    def _raise_timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd=["dbt", "run"], timeout=1)

    monkeypatch.setattr(run_nightly.shutil, "which", lambda _name: "/usr/bin/dbt")
    monkeypatch.setattr(run_nightly.subprocess, "run", _raise_timeout)

    with pytest.raises(subprocess.TimeoutExpired):
        runner.run(run_id="run-1", run_date=date(2024, 1, 2))

    assert "dbt command timed out" in caplog.text


def test_main_applies_connect_timeout_to_dsn(monkeypatch):
    connect_calls = []

    def _fake_connect(dsn, **_kwargs):
        connect_calls.append(dsn)
        return _FakeConnection()

    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="fixed-run-id",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start=None,
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(run_nightly.psycopg2, "connect", _fake_connect)
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _FakePipeline)
    monkeypatch.setattr(
        run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {}
    )
    monkeypatch.setattr(
        run_nightly,
        "_fetch_pipeline_run_record",
        lambda *_args, **_kwargs: {"status": "SUCCESS"},
    )
    monkeypatch.setattr(run_nightly, "_emit_summary", lambda *_args, **_kwargs: None)

    exit_code = run_nightly.main()

    assert exit_code == 0
    assert len(connect_calls) == 1
    assert "connect_timeout=" in connect_calls[0]


def test_local_dbt_runner_success_still_invokes_dbt(monkeypatch):
    calls = []

    def _fake_run(cmd, check, timeout):
        calls.append((cmd, check, timeout))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(run_nightly.shutil, "which", lambda _name: "/usr/bin/dbt")
    monkeypatch.setattr(run_nightly.subprocess, "run", _fake_run)

    runner = run_nightly.LocalDbtRunner(raw_schema="raw_custom")
    runner.run(run_id="run-1", run_date=date(2024, 1, 2))

    assert len(calls) == 1
    cmd, check, timeout = calls[0]
    assert cmd[0] == "dbt"
    assert "run" in cmd
    assert check is True
    assert timeout == run_nightly.DBT_COMMAND_TIMEOUT_SECONDS


def test_local_dbt_runner_raises_clear_error_when_dbt_missing(monkeypatch):
    monkeypatch.setattr(run_nightly.shutil, "which", lambda _name: None)
    runner = run_nightly.LocalDbtRunner(raw_schema="raw")

    with pytest.raises(RuntimeError, match="dbt CLI is not available"):
        runner.run(run_id="run-1", run_date=date(2024, 1, 2))


def test_local_dbt_runner_defaults_to_single_selection_mode():
    runner = run_nightly.LocalDbtRunner(raw_schema="raw")
    payload = runner._vars_payload(run_id="run-1", run_date=date(2024, 1, 2))
    assert payload == {
        "dbt_run_selection_mode": "single",
        "run_id": "run-1",
        "run_date": "2024-01-02",
    }


def test_local_dbt_runner_range_mode_requires_date_range():
    with pytest.raises(ValueError, match="Range selection mode requires both"):
        run_nightly.LocalDbtRunner(
            raw_schema="raw",
            dbt_run_selection_mode="range",
            dbt_range_start_date="2024-01-01",
            dbt_range_end_date=None,
        )


def test_local_dbt_runner_range_mode_vars_payload():
    runner = run_nightly.LocalDbtRunner(
        raw_schema="raw",
        dbt_run_selection_mode="range",
        dbt_range_start_date="2024-01-01",
        dbt_range_end_date="2024-01-02",
    )
    payload = runner._vars_payload(run_id="run-1", run_date=date(2024, 1, 2))
    assert payload == {
        "dbt_run_selection_mode": "range",
        "run_id": "run-1",
        "run_date": "2024-01-02",
        "dbt_range_start_date": "2024-01-01",
        "dbt_range_end_date": "2024-01-02",
    }


def test_local_dbt_runner_rejects_unknown_selection_mode():
    with pytest.raises(ValueError, match="must be 'single' or 'range'"):
        run_nightly.LocalDbtRunner(
            raw_schema="raw",
            dbt_run_selection_mode="invalid",
        )


def test_main_fails_fast_when_dbt_enabled_without_strategy(monkeypatch):
    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="fixed-run-id",
            skip_dbt=False,
            summary_json=None,
            watermark_override_start=None,
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(run_nightly.shutil, "which", lambda _name: None)

    with pytest.raises(run_nightly.SchedulerConfigError, match="dbt execution is enabled"):
        run_nightly.main()


def test_main_without_watermark_override_keeps_baseline_behavior(monkeypatch):
    apply_calls = []

    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="fixed-run-id",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start=None,
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(
        run_nightly.psycopg2, "connect", lambda _dsn, **_kwargs: _FakeConnection()
    )
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _FakePipeline)
    monkeypatch.setattr(run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        run_nightly,
        "_fetch_pipeline_run_record",
        lambda *_args, **_kwargs: {"status": "SUCCESS"},
    )
    monkeypatch.setattr(run_nightly, "_emit_summary", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        run_nightly,
        "_apply_watermark_override",
        lambda *_args, **_kwargs: apply_calls.append("called"),
    )

    assert run_nightly.main() == 0
    assert apply_calls == []


def test_main_applies_valid_watermark_override(monkeypatch):
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="fixed-run-id",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start="2024-01-01T03:00:00-05:00",
            watermark_override_tables="app.customers, app.orders",
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(
        run_nightly.psycopg2, "connect", lambda _dsn, **_kwargs: _FakeConnection()
    )
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _FakePipeline)
    monkeypatch.setattr(run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        run_nightly,
        "_fetch_pipeline_run_record",
        lambda *_args, **_kwargs: {"status": "SUCCESS"},
    )
    monkeypatch.setattr(run_nightly, "_emit_summary", lambda *_args, **_kwargs: None)

    def _capture_override(_conn, *, raw_schema, source_tables, override_start):
        captured["raw_schema"] = raw_schema
        captured["source_tables"] = source_tables
        captured["override_start"] = override_start

    monkeypatch.setattr(run_nightly, "_apply_watermark_override", _capture_override)

    assert run_nightly.main() == 0
    assert captured["source_tables"] == ["app.customers", "app.orders"]
    assert captured["override_start"].isoformat() == "2024-01-01T08:00:00+00:00"


def test_main_invalid_watermark_override_fails_fast(monkeypatch):
    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="fixed-run-id",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start="not-a-timestamp",
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(
        run_nightly.psycopg2, "connect", lambda _dsn, **_kwargs: _FakeConnection()
    )
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _FakePipeline)
    monkeypatch.setattr(run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {})

    with pytest.raises(ValueError, match="Invalid --watermark-override-start format"):
        run_nightly.main()


def test_parse_watermark_override_tables_unknown_entries_include_remediation():
    sources = [
        run_nightly.SourceTableConfig(
            source_table="app.customers",
            raw_table="raw.customers",
            columns=("customer_id",),
        ),
        run_nightly.SourceTableConfig(
            source_table="app.orders",
            raw_table="raw.orders",
            columns=("order_id",),
        ),
    ]

    with pytest.raises(ValueError, match="Unknown --watermark-override-tables entries") as exc:
        run_nightly._parse_watermark_override_tables(
            "app.customers,app.unknown",
            sources=sources,
        )

    message = str(exc.value)
    assert "Remediation:" in message
    assert "app.customers" in message
    assert "app.orders" in message


def test_parse_watermark_override_start_future_includes_remediation():
    with pytest.raises(ValueError, match="cannot be in the future") as exc:
        run_nightly._parse_watermark_override_start(
            "2999-01-01T00:00:00Z",
            allow_future=False,
        )

    message = str(exc.value)
    assert "Remediation:" in message
    assert "--allow-future-watermark-override" in message


def test_main_configures_tracing_and_wraps_run_in_root_span(monkeypatch):
    observed: dict[str, object] = {"spans": []}

    class _Span:
        def __init__(self, name: str):
            self.name = name
            self.attributes: dict[str, object] = {}

        def __enter__(self):
            observed["spans"].append(self)
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def set_attribute(self, key: str, value: object) -> None:
            self.attributes[key] = value

    class _Tracer:
        def start_as_current_span(self, name: str):
            return _Span(name)

    monkeypatch.setattr(
        run_nightly.argparse.ArgumentParser,
        "parse_args",
        lambda _self: Namespace(
            dsn="postgresql://user:pass@localhost:5432/db",
            run_date="2024-01-02",
            allow_rerun=True,
            run_id="trace-run-id",
            skip_dbt=True,
            summary_json=None,
            watermark_override_start=None,
            watermark_override_tables=None,
            allow_future_watermark_override=False,
        ),
    )
    monkeypatch.setattr(run_nightly, "configure_tracing_with_settings", lambda *_args: None)
    monkeypatch.setattr(run_nightly, "instrument_psycopg2_tracing", lambda: None)
    monkeypatch.setattr(run_nightly, "_get_pipeline_tracer", lambda: _Tracer())
    monkeypatch.setattr(
        run_nightly.psycopg2, "connect", lambda _dsn, **_kwargs: _FakeConnection()
    )
    monkeypatch.setattr(run_nightly, "NightlyPipeline", _FakePipeline)
    monkeypatch.setattr(run_nightly, "_collect_watermarks", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        run_nightly,
        "_fetch_pipeline_run_record",
        lambda *_args, **_kwargs: {"status": "SUCCESS"},
    )
    monkeypatch.setattr(run_nightly, "_emit_summary", lambda *_args, **_kwargs: None)

    assert run_nightly.main() == 0
    assert len(observed["spans"]) == 1
    span = observed["spans"][0]
    assert span.name == "nightly_pipeline.run"
    assert span.attributes["run_id"] == "trace-run-id"
    assert span.attributes["run_date"] == "2024-01-02"
