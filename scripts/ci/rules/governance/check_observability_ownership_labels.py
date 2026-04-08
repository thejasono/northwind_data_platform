#!/usr/bin/env python3
"""Fail when observability ownership labels keep template placeholder values."""
from __future__ import annotations

import re
import sys
from pathlib import Path

RULES_FILE = Path("prometheus/rules/api_slo_alerts.yml")
PLACEHOLDER_LABELS = {
    "team": {"sre", "changeme", "replace-me"},
    "service": {"api", "service", "changeme", "replace-me"},
}
TEMPLATE_VALUE_PATTERNS = {
    "service": (re.compile(r"^template[-_].*"),),
}


def main() -> int:
    if not RULES_FILE.exists():
        print(f"Missing required file: {RULES_FILE}", file=sys.stderr)
        return 1

    failures: list[str] = []
    for line_no, line in enumerate(RULES_FILE.read_text(encoding="utf-8").splitlines(), start=1):
        m = re.match(r"\s*(team|service):\s*['\"]?([^'\"#]+)['\"]?", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip().lower()
        if value in PLACEHOLDER_LABELS[key]:
            failures.append(
                f"{RULES_FILE}:{line_no}: label `{key}: {value}` is a template placeholder; replace with production ownership metadata"
            )
            continue

        for pattern in TEMPLATE_VALUE_PATTERNS.get(key, ()):
            if pattern.match(value):
                failures.append(
                    f"{RULES_FILE}:{line_no}: label `{key}: {value}` matches a forbidden template naming pattern; use an explicit production-owned service name"
                )
                break

    if failures:
        print("Observability ownership label check failed:", file=sys.stderr)
        for item in failures:
            print(f"- {item}", file=sys.stderr)
        return 1

    print("Observability ownership label check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
