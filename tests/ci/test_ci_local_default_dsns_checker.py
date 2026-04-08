from __future__ import annotations

import subprocess
import sys


def test_local_default_dsn_checker_passes_for_repo_defaults() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/ci/rules/governance/check_local_default_dsns.py"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Local default DSN guard passed." in result.stdout
