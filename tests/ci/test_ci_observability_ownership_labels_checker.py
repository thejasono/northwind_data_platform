from __future__ import annotations

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_checker_fails_for_placeholder_labels(tmp_path, monkeypatch):
    checker = load_ci_checker("check_observability_ownership_labels.py")
    rules = tmp_path / "api_slo_alerts.yml"
    rules.write_text(
        "labels:\n  team: sre\n  service: api\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(checker, "RULES_FILE", rules)

    code, stderr = run_checker_main(checker)
    assert code == 1
    assert "template placeholder" in stderr


def test_checker_passes_for_non_placeholder_labels(tmp_path, monkeypatch):
    checker = load_ci_checker("check_observability_ownership_labels.py")
    rules = tmp_path / "api_slo_alerts.yml"
    rules.write_text(
        "labels:\n  team: data-platform\n  service: orders-api\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(checker, "RULES_FILE", rules)

    code, _ = run_checker_main(checker)
    assert code == 0
