#!/usr/bin/env python3
"""Ensure operations runbooks exist and contain required response sections."""
from __future__ import annotations

import sys
from pathlib import Path
import re

REQUIRED_DIRECTORIES = [Path("docs/domains/operations/runbooks")]
REQUIRED_SECTIONS = {
    "owner": {"owner"},
    "escalation path": {"escalation path"},
    "detection signals": {"detection signals"},
    "first-response commands": {"first-response commands"},
    "mitigation steps": {"mitigation steps"},
    "post-incident follow-up template": {"post-incident follow-up template"},
}

HEADING_PATTERN = re.compile(r"(?m)^\s{0,3}#{2,6}\s+(.+?)\s*$")


def _normalize_heading(value: str) -> str:
    normalized = value.strip().lower()
    normalized = normalized.replace("–", "-").replace("—", "-")
    normalized = re.sub(r"[`:*_]", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def _collect_markdown_docs() -> list[Path]:
    docs: list[Path] = []
    for base in REQUIRED_DIRECTORIES:
        if not base.exists():
            continue
        docs.extend(sorted(path for path in base.glob("*.md") if path.name != "index.md"))
    return docs


def _missing_sections(path: Path) -> list[str]:
    content = path.read_text(encoding="utf-8")
    headings = {_normalize_heading(item) for item in HEADING_PATTERN.findall(content)}
    missing: list[str] = []
    for section, aliases in REQUIRED_SECTIONS.items():
        if headings.isdisjoint({_normalize_heading(alias) for alias in aliases}):
            missing.append(section)
    return missing


def main() -> int:
    docs = _collect_markdown_docs()
    if not docs:
        print(
            "Operations readiness check failed: no docs found in docs/domains/operations/runbooks",
            file=sys.stderr,
        )
        return 1

    failures: list[str] = []
    for path in docs:
        missing = _missing_sections(path)
        if missing:
            failures.append(f"{path}: missing sections -> {', '.join(missing)}")

    if failures:
        print("Operations readiness check failed:", file=sys.stderr)
        for item in failures:
            print(f"- {item}", file=sys.stderr)
        return 1

    print("Operations readiness check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
