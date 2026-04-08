from __future__ import annotations

import json

import pytest

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_openapi_diff_checker(tmp_path, monkeypatch):
    checker = load_ci_checker("check_openapi_breaking_changes.py")
    baseline = tmp_path / "baseline.json"
    current = tmp_path / "current.json"
    approvals = tmp_path / "approvals.txt"

    baseline.write_text('{"paths": {"/api/v1/orders": {"post": {}}}}', encoding="utf-8")
    current.write_text('{"paths": {}}', encoding="utf-8")
    approvals.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        [
            "check_openapi_breaking_changes.py",
            "--baseline",
            str(baseline),
            "--current",
            str(current),
            "--approval-file",
            str(approvals),
        ],
    )
    code, _ = run_checker_main(checker)
    assert code == 1

    approvals.write_text("APPROVED: remove path /api/v1/orders\n", encoding="utf-8")
    code, _ = run_checker_main(checker)
    assert code == 0

    baseline.write_text(
        json.dumps(
            {
                "paths": {},
                "components": {
                    "schemas": {
                        "Order": {
                            "type": "object",
                            "properties": {"id": {"type": "integer"}},
                            "required": ["id"],
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    current.write_text(
        json.dumps(
            {
                "paths": {},
                "components": {
                    "schemas": {
                        "Order": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "status": {"type": "string"},
                            },
                            "required": ["id", "status"],
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    approvals.write_text("", encoding="utf-8")
    code, _ = run_checker_main(checker)
    assert code == 1


def test_runtime_main_private_shim_dependency_checker_blocks_any_private_symbol(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_main_private_shim_dependencies.py")
    tests_root = tmp_path / "tests"
    tests_root.mkdir()
    (tests_root / "test_new.py").write_text(
        "from app.runtime import main as app_main\n"
        "assert app_main._new_private_symbol is not None\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "TESTS_ROOT", tests_root)
    monkeypatch.setattr(checker, "ALLOWED_DEPENDENCIES", {})

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "_new_private_symbol" in stderr


def test_runtime_main_private_shim_dependency_checker_blocks_monkeypatch_alias_usage(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_main_private_shim_dependencies.py")
    tests_root = tmp_path / "tests"
    tests_root.mkdir()
    test_file = tests_root / "test_new.py"
    test_file.write_text(
        "from app.runtime import main as app_main\n"
        "monkeypatch.setattr(app_main, \"_removed_private_symbol\", lambda *_: {})\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "TESTS_ROOT", tests_root)
    monkeypatch.setattr(checker, "ALLOWED_DEPENDENCIES", {})

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "_removed_private_symbol" in stderr


def test_runtime_main_private_shim_dependency_checker_passes_without_private_usage(tmp_path, monkeypatch):
    checker = load_ci_checker("check_runtime_main_private_shim_dependencies.py")
    tests_root = tmp_path / "tests"
    tests_root.mkdir()
    (tests_root / "test_clean.py").write_text(
        "def test_ok():\n"
        "    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "TESTS_ROOT", tests_root)
    monkeypatch.setattr(checker, "ALLOWED_DEPENDENCIES", {})

    code, stderr = run_checker_main(checker)
    assert code == 0
    assert stderr == ""


def test_env_not_tracked_checker_strict_mode_fails_when_env_tracked(monkeypatch):
    checker = load_ci_checker("check_env_not_tracked.py")

    monkeypatch.delenv("ALLOW_TRACKED_DOTENV", raising=False)
    monkeypatch.setattr(
        checker.subprocess,
        "run",
        lambda *args, **kwargs: checker.subprocess.CompletedProcess(args=args[0], returncode=0, stdout=".env\n", stderr=""),
    )

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert stderr == ""


def test_env_not_tracked_checker_lenient_mode_warns_when_env_tracked(monkeypatch):
    checker = load_ci_checker("check_env_not_tracked.py")

    monkeypatch.setenv("ALLOW_TRACKED_DOTENV", "true")
    monkeypatch.setattr(
        checker.subprocess,
        "run",
        lambda *args, **kwargs: checker.subprocess.CompletedProcess(args=args[0], returncode=0, stdout=".env\n", stderr=""),
    )

    code, stderr = run_checker_main(checker)
    assert code == 0
    assert stderr == ""
