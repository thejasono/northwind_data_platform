from __future__ import annotations

from pathlib import Path

from tests.helpers.ci_checker import load_ci_checker


def test_secrets_directory_is_scanned_except_approved_examples(tmp_path, monkeypatch):
    checker = load_ci_checker("check_repository_secrets.py")

    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()

    flagged_secret = secrets_dir / "production.json"
    flagged_secret.write_text('{"token": "ghp_abcdefghijklmnopqrstuvwxyz123456"}\n')

    approved_example = secrets_dir / "sample.example.json"
    approved_example.write_text('{"token": "ghp_abcdefghijklmnopqrstuvwxyz123456"}\n')

    monkeypatch.chdir(tmp_path)

    files = checker.iter_files(Path("."))
    assert Path("secrets/production.json") in files
    assert Path("secrets/sample.example.json") not in files

    findings = checker.scan_file(Path("secrets/production.json"))
    assert findings == [
        "secrets/production.json:1 GitHub personal access token",
    ]
