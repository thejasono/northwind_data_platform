from __future__ import annotations

from types import SimpleNamespace

import scripts.pipeline.dbt_precheck_raw as precheck


def test_main_skips_bootstrap_when_initial_check_passes(monkeypatch):
    monkeypatch.setattr(precheck, "parse_args", lambda: SimpleNamespace(dsn="postgres://dsn"))

    check_calls: list[str] = []
    bootstrap_calls: list[str] = []

    def fake_check() -> int:
        check_calls.append("check")
        return 0

    def fake_bootstrap(*args, **kwargs) -> int:
        bootstrap_calls.append("bootstrap")
        return 0

    monkeypatch.setattr(precheck, "run_check_raw_relations", fake_check)
    monkeypatch.setattr(precheck, "run_nightly_bootstrap", fake_bootstrap)

    assert precheck.main() == 0
    assert check_calls == ["check"]
    assert bootstrap_calls == []


def test_main_bootstraps_then_passes_recheck(monkeypatch):
    monkeypatch.setattr(precheck, "parse_args", lambda: SimpleNamespace(dsn="postgres://dsn"))

    calls: list[tuple[str, object]] = []

    def fake_check() -> int:
        calls.append(("check", None))
        return 1 if len([c for c in calls if c[0] == "check"]) == 1 else 0

    def fake_bootstrap(dsn: str) -> int:
        calls.append(("bootstrap", dsn))
        return 0

    monkeypatch.setattr(precheck, "run_check_raw_relations", fake_check)
    monkeypatch.setattr(precheck, "run_nightly_bootstrap", fake_bootstrap)

    assert precheck.main() == 0
    assert calls[0][0] == "check"
    assert calls[1] == ("bootstrap", "postgres://dsn")


def test_main_exits_nonzero_when_recheck_still_fails(monkeypatch):
    monkeypatch.setattr(precheck, "parse_args", lambda: SimpleNamespace(dsn="postgres://dsn"))

    return_codes = iter([1, 1])

    monkeypatch.setattr(precheck, "run_check_raw_relations", lambda: next(return_codes))
    monkeypatch.setattr(precheck, "run_nightly_bootstrap", lambda *_args, **_kwargs: 0)

    assert precheck.main() == 1


def test_run_nightly_bootstrap_passes_override_args_from_env(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd: list[str]):
        calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setenv("WATERMARK_OVERRIDE_START", "2024-01-01T00:00:00Z")
    monkeypatch.setenv("WATERMARK_OVERRIDE_TABLES", "app.customers,app.orders")
    monkeypatch.setenv("ALLOW_FUTURE_WATERMARK_OVERRIDE", "true")
    monkeypatch.setattr(precheck.subprocess, "run", fake_run)

    assert precheck.run_nightly_bootstrap("postgres://dsn") == 0
    assert calls[0] == [
        "python",
        "-m",
        "scripts.pipeline.run_nightly",
        "--dsn",
        "postgres://dsn",
        "--allow-rerun",
        "--skip-dbt",
        "--watermark-override-start",
        "2024-01-01T00:00:00Z",
        "--watermark-override-tables",
        "app.customers,app.orders",
        "--allow-future-watermark-override",
    ]


def test_preflight_hint_emits_when_watermark_overrides_present(monkeypatch, capsys):
    monkeypatch.setenv("WATERMARK_OVERRIDE_START", "2024-01-01T00:00:00Z")
    monkeypatch.setenv("WATERMARK_OVERRIDE_TABLES", "app.customers,app.orders")

    precheck._print_override_preflight_hint()

    captured = capsys.readouterr()
    assert "Watermark override env vars detected" in captured.err
    assert "app.customers,app.orders" in captured.err


def test_preflight_hint_noop_without_overrides(monkeypatch, capsys):
    monkeypatch.delenv("WATERMARK_OVERRIDE_START", raising=False)
    monkeypatch.delenv("WATERMARK_OVERRIDE_TABLES", raising=False)
    monkeypatch.delenv("ALLOW_FUTURE_WATERMARK_OVERRIDE", raising=False)

    precheck._print_override_preflight_hint()

    captured = capsys.readouterr()
    assert captured.err == ""
