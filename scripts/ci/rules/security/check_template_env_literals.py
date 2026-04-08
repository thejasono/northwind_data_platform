#!/usr/bin/env python3
"""Fail CI when shared/production env templates include project-coupled literals."""

from __future__ import annotations

import sys
from pathlib import Path
from scripts.ci.lib.reporting import report_failures

FILES = (Path('.env.shared'), Path('.env.prod.example'))
FORBIDDEN_TOKENS = ('northwind',)


def main() -> int:
    failures: list[str] = []
    for path in FILES:
        if not path.exists():
            failures.append(f"{path}: file not found")
            continue

        for line_number, raw_line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue

            key, value = line.split('=', 1)
            lowered = value.lower()
            for token in FORBIDDEN_TOKENS:
                if token in lowered:
                    failures.append(
                        f"{path}:{line_number}: `{key}` contains forbidden project-coupled token `{token}`"
                    )

    return report_failures(
        'Template env literal guard',
        failures,
        'Template env literal guard passed.',
    )


if __name__ == '__main__':
    raise SystemExit(main())
