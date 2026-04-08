from __future__ import annotations

import json
from pathlib import Path

from tests.helpers.ci_checker import load_ci_checker, run_checker_main


def test_operations_readiness_checker(tmp_path, monkeypatch):
    checker = load_ci_checker("check_operations_readiness.py")
    runbooks = tmp_path / "docs" / "runbooks"
    operations = tmp_path / "docs" / "operations"
    runbooks.mkdir(parents=True)
    operations.mkdir(parents=True)

    (runbooks / "incomplete.md").write_text("# Runbook\n## Owner\n", encoding="utf-8")
    monkeypatch.setattr(checker, "REQUIRED_DIRECTORIES", [runbooks, operations])
    code, _ = run_checker_main(checker)
    assert code == 1

    (runbooks / "incomplete.md").unlink()

    content = """
# Runbook
## Owner
api-oncall
## Escalation path
sre-manager
## Detection signals
alert and metric anomalies
## First-response commands
run health checks
## Mitigation steps
isolate impact and fail over
## Post-incident follow-up template
timeline, RCA, action items
"""
    (runbooks / "complete.md").write_text(content, encoding="utf-8")
    (operations / "ops.md").write_text(content, encoding="utf-8")

    code, _ = run_checker_main(checker)
    assert code == 0


def test_migration_rollback_policy_checker(tmp_path, monkeypatch):
    checker = load_ci_checker("check_migration_rollback_policy.py")
    versions = tmp_path / "versions"
    versions.mkdir()

    (versions / "0001_bad.py").write_text(
        """
revision = '0001'
down_revision = None

def upgrade():
    pass

def downgrade():
    pass
"""
    )
    monkeypatch.setattr(checker, "VERSIONS_DIR", versions)
    code, _ = run_checker_main(checker)
    assert code == 1

    (versions / "0001_bad.py").unlink()
    (versions / "0001_exempt.py").write_text(
        """
revision = '0001'
down_revision = None
# ROLLBACK_EXEMPT: irreversible data transform with restore-from-backup fallback

def upgrade():
    pass

def downgrade():
    pass
"""
    )
    code, _ = run_checker_main(checker)
    assert code == 0

    (versions / "0001_exempt.py").unlink()
    (versions / "0001_good.py").write_text(
        """
revision = '0001'
down_revision = None

def upgrade():
    pass

def downgrade():
    return None
"""
    )
    code, _ = run_checker_main(checker)
    assert code == 0


def test_migration_0005_rollback_policy_expectation():
    checker = load_ci_checker("check_migration_rollback_policy.py")
    migration = Path("migrations/versions/0005_retention_archive.py")

    assert checker._rollback_exempt_reason(migration) is None
    assert checker._downgrade_has_executable_logic(migration) is True
