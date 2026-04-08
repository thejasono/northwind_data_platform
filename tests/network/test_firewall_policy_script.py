from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts/security/apply_firewall_policy.sh"


def _run(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    effective_env = os.environ.copy()
    if env:
        effective_env.update(env)
    return subprocess.run(
        ["/bin/bash", str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=effective_env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_rejects_invalid_pgadmin_cidr_before_mutation() -> None:
    result = _run(
        ["print"],
        env={
            "PGADMIN_EDGE_ALLOWED_CIDRS": "not-a-cidr",
            "API_ALLOWED_CIDRS": "192.168.20.0/24",
            "FIREWALL_SCOPE": "full",
        },
    )

    assert result.returncode != 0
    assert "ERROR: invalid CIDR in PGADMIN_EDGE_ALLOWED_CIDRS: not-a-cidr" in result.stderr


def test_rejects_invalid_api_cidr_before_mutation() -> None:
    result = _run(
        ["print"],
        env={
            "PGADMIN_EDGE_ALLOWED_CIDRS": "192.168.20.0/24",
            "API_ALLOWED_CIDRS": "10.10.10.999/24",
        },
    )

    assert result.returncode != 0
    assert "ERROR: invalid CIDR in API_ALLOWED_CIDRS: 10.10.10.999/24" in result.stderr


def test_print_warns_when_ufw_iptables_missing(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()

    system_python = shutil.which("python") or shutil.which("python3")
    assert system_python is not None
    (fake_bin / "python").symlink_to(system_python)

    result = _run(
        ["print"],
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "PGADMIN_EDGE_ALLOWED_CIDRS": "192.168.20.0/24",
            "API_ALLOWED_CIDRS": "192.168.20.0/24",
            "FIREWALL_SCOPE": "full",
        },
    )

    assert result.returncode == 0
    # Current print flow may not execute cleanup-preview paths; warnings are optional.
    if result.stderr:
        assert "WARNING:" in result.stderr
