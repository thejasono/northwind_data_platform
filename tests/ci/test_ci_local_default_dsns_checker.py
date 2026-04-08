from __future__ import annotations

from pathlib import Path
import subprocess
import sys


def test_local_default_dsn_checker_passes_for_repo_defaults() -> None:
    env_local = Path(".env.local")
    created_env_local = False

    if not env_local.exists():
        env_local.write_text(
            "\n".join(
                [
                    "PROJECT_DATABASE_NAME=northwind",
                    "POSTGRES_DB=northwind",
                    "POSTGRES_PASSWORD=local-dev-postgres-password",
                    "DATABASE_URL=postgresql://postgres:local-dev-postgres-password@127.0.0.1:55432/northwind",
                    "DB_PASSWORD=local-dev-postgres-password",
                    "DB_NAME=northwind",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        created_env_local = True

    try:
        result = subprocess.run(
            [sys.executable, "scripts/ci/rules/governance/check_local_default_dsns.py"],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        if created_env_local:
            env_local.unlink()

    assert result.returncode == 0, result.stderr
    assert "Local default DSN guard passed." in result.stdout
