from __future__ import annotations

import json
import sys

from scripts.etl import verify_nightly_run


class _FakeCursor:
    def __init__(self):
        self._fetchone_result = (None,)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params):
        query_text = str(query)
        if "AVG((row_counts->>" in query_text:
            self._fetchone_result = (None,)

    def fetchone(self):
        return self._fetchone_result


class _FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self):
        return _FakeCursor()


class _QueryValueStub:
    def __init__(self):
        self.values = iter((1, 0, 1.0))

    def __call__(self, cur, query, params):
        return next(self.values)


def test_main_writes_summary_json_in_current_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify_nightly_run.py",
            "--dsn",
            "postgresql://example",
            "--run-date",
            "2024-01-01",
            "--summary-json",
            "verify-summary.json",
        ],
    )
    monkeypatch.setattr(
        verify_nightly_run.psycopg2, "connect", lambda dsn: _FakeConnection()
    )
    monkeypatch.setattr(
        verify_nightly_run, "RAW_TABLES", {"customers": ("customer_id",)}
    )
    monkeypatch.setattr(verify_nightly_run, "_query_value", _QueryValueStub())

    exit_code = verify_nightly_run.main()

    assert exit_code == 0
    summary_path = tmp_path / "verify-summary.json"
    assert summary_path.exists()

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["run_date"] == "2024-01-01"
    assert summary["violations"] == []
