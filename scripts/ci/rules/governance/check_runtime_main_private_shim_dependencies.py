#!/usr/bin/env python3
"""Prevent spread of tests that depend on app.runtime.main private shim globals."""

from __future__ import annotations

import re
from pathlib import Path
import sys

if __package__ in {None, ""}:
    script_path = Path(__file__).resolve()
    scripts_index = script_path.parts.index("scripts")
    repo_root = Path(*script_path.parts[:scripts_index])
    sys.path.insert(0, str(repo_root))


TESTS_ROOT = Path("tests")
TEST_GLOB = "test_*.py"
EXCLUDED_TEST_PREFIXES = ("test_ci_",)

ALLOWED_DEPENDENCIES: dict[str, set[str]] = {}

_DIRECT_ACCESS_PATTERN = re.compile(r"\bapp_main\.(_[A-Za-z0-9_]+)\b")
_MONKEYPATCH_ALIAS_PATTERN = re.compile(
    r"monkeypatch\.setattr\(\s*app_main\s*,\s*['\"](_[A-Za-z0-9_]+)['\"]"
)
_MONKEYPATCH_DOTTED_PATTERN = re.compile(
    r"monkeypatch\.setattr\(\s*['\"]app\.runtime\.main\.(_[A-Za-z0-9_]+)['\"]"
)


def _discover_dependencies(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    symbols: set[str] = set()
    for pattern in (
        _DIRECT_ACCESS_PATTERN,
        _MONKEYPATCH_ALIAS_PATTERN,
        _MONKEYPATCH_DOTTED_PATTERN,
    ):
        symbols.update(match.group(1) for match in pattern.finditer(text))
    return symbols


def main() -> int:
    failures: list[str] = []

    for test_file in sorted(TESTS_ROOT.glob(TEST_GLOB)):
        if any(test_file.name.startswith(prefix) for prefix in EXCLUDED_TEST_PREFIXES):
            continue
        rel = str(test_file)
        used = _discover_dependencies(test_file)
        for symbol in sorted(used):
            allowed_files = ALLOWED_DEPENDENCIES.get(symbol)
            if allowed_files is None:
                failures.append(
                    f"{rel} introduces new app.runtime.main private shim dependency: {symbol}"
                )
                continue
            if rel not in allowed_files:
                failures.append(
                    f"{rel} uses {symbol}, but symbol is only allowlisted for: {sorted(allowed_files)}"
                )

    if failures:
        print("runtime main private shim dependency guard failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("runtime main private shim dependency guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
