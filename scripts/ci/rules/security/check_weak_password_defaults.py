#!/usr/bin/env python3
"""Fail CI when tracked profile/manifest files introduce weak password defaults."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

TRACKED_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|/)profiles(?:\.[^/]+)?\.ya?ml$"),
    re.compile(r"(^|/).*manifest.*\.ya?ml$"),
)

WEAK_PASSWORD_LITERALS: tuple[str, ...] = (
    "postgres",
    "password",
    "changeme",
    "change-me",
    "local-dev-postgres-password",
)

DB_PASSWORD_ENV_FALLBACK = re.compile(
    r"env_var\(\s*['\"]DB_PASSWORD['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)"
)

INLINE_DB_PASSWORD = re.compile(
    r"\b(?:DB_PASSWORD|POSTGRES_PASSWORD|PGADMIN_DEFAULT_PASSWORD)\b\s*[:=]\s*['\"]?([^'\"\s#]+)"
)


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files"],
        check=True,
        capture_output=True,
        text=True,
    )
    paths = [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]
    return [
        path
        for path in paths
        if any(pattern.search(path.as_posix()) for pattern in TRACKED_PATH_PATTERNS)
    ]


def is_weak(value: str) -> bool:
    normalized = value.strip().strip("\"'").lower()
    return any(token in normalized for token in WEAK_PASSWORD_LITERALS)


def main() -> int:
    violations: list[str] = []

    for path in tracked_files():
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            fallback = DB_PASSWORD_ENV_FALLBACK.search(line)
            if fallback and is_weak(fallback.group(1)):
                violations.append(
                    f"{path}:{line_no} DB_PASSWORD fallback uses weak default '{fallback.group(1)}'"
                )

            inline_password = INLINE_DB_PASSWORD.search(line)
            if inline_password:
                value = inline_password.group(1)
                if "${" in line:
                    continue
                if is_weak(value):
                    violations.append(
                        f"{path}:{line_no} inline password default uses weak literal '{value}'"
                    )

    if violations:
        print("Weak password default policy violations detected:", file=sys.stderr)
        for violation in violations:
            print(f" - {violation}", file=sys.stderr)
        return 1

    print("No weak password defaults found in tracked profiles/manifests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
