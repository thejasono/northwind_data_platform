#!/usr/bin/env python3
"""Ensure migrations provide downgrade logic or explicit rollback exemption."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from scripts.ci.lib.reporting import report_failures

VERSIONS_DIR = Path("migrations/versions")
EXEMPT_PATTERN = re.compile(r"ROLLBACK_EXEMPT:\s*(.+)")


def _downgrade_has_executable_logic(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "downgrade":
            body = [
                stmt
                for stmt in node.body
                if not (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                )
            ]
            if not body:
                return False
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                return False
            return True
    return False


def _rollback_exempt_reason(path: Path) -> str | None:
    match = EXEMPT_PATTERN.search(path.read_text(encoding="utf-8"))
    if not match:
        return None
    reason = match.group(1).strip()
    return reason or None


def main() -> int:
    if not VERSIONS_DIR.exists():
        print(f"missing migrations directory: {VERSIONS_DIR}", file=sys.stderr)
        return 1

    failures: list[str] = []
    for migration in sorted(VERSIONS_DIR.glob("*.py")):
        has_logic = _downgrade_has_executable_logic(migration)
        exempt_reason = _rollback_exempt_reason(migration)
        if has_logic:
            continue
        if exempt_reason:
            continue
        failures.append(
            f"{migration}: migration must implement executable downgrade() logic or include `ROLLBACK_EXEMPT: <rationale>`"
        )

    return report_failures(
        "Migration rollback policy check",
        failures,
        "Migration rollback policy check passed.",
    )


if __name__ == "__main__":
    raise SystemExit(main())
