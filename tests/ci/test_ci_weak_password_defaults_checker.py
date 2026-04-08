from __future__ import annotations

from pathlib import Path

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_weak_password_defaults_checker_fails_for_db_password_fallback(tmp_path, monkeypatch):
    checker = load_ci_checker("check_weak_password_defaults.py")

    (tmp_path / "profiles.yml").write_text(
        """
analytics:
  outputs:
    dev:
      password: "{{ env_var('DB_PASSWORD', 'postgres') }}"
""",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(checker, "tracked_files", lambda: [Path("profiles.yml")])
    code, stderr = run_checker_main(checker)

    assert code == 1
    assert "DB_PASSWORD fallback uses weak default" in stderr


def test_weak_password_defaults_checker_passes_for_required_password(tmp_path, monkeypatch):
    checker = load_ci_checker("check_weak_password_defaults.py")

    (tmp_path / "profiles.yml").write_text(
        """
analytics:
  outputs:
    dev:
      password: "{{ env_var('DB_PASSWORD') }}"
""",
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(checker, "tracked_files", lambda: [Path("profiles.yml")])
    code, stderr = run_checker_main(checker)

    assert code == 0
    assert stderr == ""
