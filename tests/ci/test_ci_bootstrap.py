from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.ci.lib.bootstrap import ensure_repo_root_on_path


REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_BOOTSTRAP_LOOP = 'while REPO_ROOT != REPO_ROOT.parent and not (REPO_ROOT / ".git").exists():'
BOOTSTRAP_HELPER_CALL = "ensure_repo_root_on_path(__file__)"


def test_bootstrap_helper_adds_repo_root() -> None:
    before = list(sys.path)
    try:
        repo_root = ensure_repo_root_on_path(__file__)
        assert repo_root == REPO_ROOT
        assert str(REPO_ROOT) in sys.path
    finally:
        sys.path[:] = before


def test_ci_script_direct_execution_mode_still_works() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/ci/rules/governance/check_rule_catalog_integrity.py"],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0
    assert "Rule catalog integrity check passed" in result.stdout


def test_no_ci_script_contains_duplicated_bootstrap_preamble_pattern() -> None:
    offenders: list[str] = []
    for script in (REPO_ROOT / "scripts/ci").rglob("*.py"):
        text = script.read_text(encoding="utf-8")
        if LEGACY_BOOTSTRAP_LOOP in text and BOOTSTRAP_HELPER_CALL in text:
            offenders.append(str(script.relative_to(REPO_ROOT)))
    assert offenders == []
