#!/usr/bin/env python3
"""Fail CI when blocked project-specific literals appear in production-scope files."""

from __future__ import annotations

from pathlib import Path
import re
from scripts.ci.lib.reporting import report_failures

FILE_PATTERNS = (
    "docker-compose.prod.yaml",
    "alertmanager/alertmanager.yml",
    "prometheus.yml",
    "prometheus/rules/*.yml",
    "prometheus/rules/*.yaml",
)

BLOCKED_PATTERNS = {
    r"(?i)northwind": "Replace project-specific branding with tenant/project env vars or neutral names.",
    r"#northwind-[a-z0-9_-]+": "Use an environment variable-backed alert channel (for example ALERTMANAGER_SLACK_CHANNEL).",
    r"runbooks\.northwind\.internal": "Use environment-driven runbook URLs (for example ALERTMANAGER_RUNBOOK_URL).",
}


def iter_files() -> list[Path]:
    files: list[Path] = []
    for pattern in FILE_PATTERNS:
        files.extend(sorted(Path(".").glob(pattern)))
    return [p for p in files if p.is_file()]


def main() -> int:
    failures: list[str] = []
    for path in iter_files():
        for line_no, line in enumerate(path.read_text().splitlines(), start=1):
            for pattern, hint in BLOCKED_PATTERNS.items():
                if re.search(pattern, line):
                    if pattern == r"(?i)northwind" and "northwind.sql" in line:
                        continue
                    failures.append(
                        f"{path}:{line_no}: blocked literal matched /{pattern}/. {hint}"
                    )

    return report_failures(
        "Production literal policy check",
        failures,
        "Production literal policy check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
