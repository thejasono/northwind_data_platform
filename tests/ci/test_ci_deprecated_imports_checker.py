from __future__ import annotations

from pathlib import Path

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_deprecated_imports_checker_blocks_removed_shim_paths(tmp_path, monkeypatch, capsys):
    checker = load_ci_checker("check_deprecated_imports.py")
    app_dir = tmp_path / "app"
    tests_dir = tmp_path / "tests"
    scripts_dir = tmp_path / "scripts"
    app_dir.mkdir()
    tests_dir.mkdir()
    scripts_dir.mkdir()

    (tests_dir / "test_shims.py").write_text(
        "from app import api as app_api\nimport app.compat.database\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "SCAN_DIRS", (app_dir, tests_dir, scripts_dir))

    code, _ = run_checker_main(checker)
    output = capsys.readouterr().out

    assert code == 1
    assert "deprecated import 'app.api'" in output
    assert "deprecated import 'app.compat.database'" in output


def test_deprecated_imports_checker_passes_for_canonical_imports(tmp_path, monkeypatch):
    checker = load_ci_checker("check_deprecated_imports.py")
    app_dir = tmp_path / "app"
    tests_dir = tmp_path / "tests"
    scripts_dir = tmp_path / "scripts"
    app_dir.mkdir()
    tests_dir.mkdir()
    scripts_dir.mkdir()

    (tests_dir / "test_clean.py").write_text(
        "from app.runtime import main as app_main\nimport app.db\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "SCAN_DIRS", (app_dir, tests_dir, scripts_dir))

    code, stderr = run_checker_main(checker)

    assert code == 0
    assert stderr == ""
